"""The gateway instance the views serve. Built once from the
environment on first use, or set explicitly with configure() (tests, the run_gateway command)."""
from __future__ import annotations

import logging
import threading
from pathlib import Path

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from .app import Gateway, SourceLimiter
from .archive import RawArchive
from .config import gateway_environ, load_config, parse_networks
from hajiri.core.sealing import TemplateSealer

from .punch import Signer, TemplateCipher
from .store import MemoryStore, PostgresStore

log = logging.getLogger('hajiri.gateway')

_lock = threading.Lock()
_gateway: Gateway | None = None

_LEVELS = {'fatal': logging.CRITICAL, 'error': logging.ERROR, 'warn': logging.WARNING, 'info': logging.INFO,
           'debug': logging.DEBUG, 'trace': logging.DEBUG}


def configure(gw: Gateway | None) -> None:
    global _gateway
    with _lock:
        _gateway = gw


def current() -> Gateway:
    global _gateway
    if _gateway is None:
        with _lock:
            if _gateway is None:
                _gateway = build_gateway()
    return _gateway


def forget_data_keys() -> None:
    """Drop the data keys .env gave this process (run_gateway, once templates are sealed): nothing in the
    gateway can then decrypt what it stores. Better still, never give them to the gateway."""
    import os

    from hajiri.core import crypto
    for name in ('DATA_ENCRYPTION_KEY', 'DATA_ENCRYPTION_KEYS', 'DATA_ENCRYPTION_KEY_ACTIVE'):
        os.environ.pop(name, None)
        setattr(settings, name, '')
    crypto.field_cipher.cache_clear()


def raw_archive_dir(cfg, origin: dict) -> Path:
    """GATEWAY_RAW_DIR as an absolute path: a relative one is relative to the env file that set it, otherwise to
    the folder of manage.py (raw_archive reads the same folder)."""
    raw_dir = Path(cfg.GATEWAY_RAW_DIR)
    if not raw_dir.is_absolute():
        raw_dir = Path(origin.get('GATEWAY_RAW_DIR') or settings.BASE_DIR) / raw_dir
    return raw_dir.resolve()


def build_gateway(env: dict | None = None, *, memory: bool = False) -> Gateway:
    """Build the gateway from `env`, or by default from the process environment plus the gateway's own env file
    (gateway.env, see config.gateway_environ)."""
    if env is None:
        env, origin = gateway_environ()
    else:
        env, origin = dict(env), {}
    cfg = load_config(env)
    log.setLevel(_LEVELS[cfg.LOG_LEVEL])
    # An ephemeral key makes every stored punch signature unverifiable after a restart: only in explicit
    # development mode (GATEWAY_DEV_MODE=true, or run_gateway --memory, which saves nothing), never in production.
    # A deployment supplies the key in gateway.env or the environment (punch.generate_signing_key makes one).
    if not cfg.GATEWAY_SIGNING_KEY:
        if env.get('NODE_ENV') == 'production':
            raise ImproperlyConfigured('GATEWAY_SIGNING_KEY is required when NODE_ENV=production')
        if not (cfg.GATEWAY_DEV_MODE or memory):
            raise ImproperlyConfigured(
                'GATEWAY_SIGNING_KEY is required: add one to gateway.env '
                '(or set GATEWAY_DEV_MODE=true to develop with a throwaway key)')
    signer = Signer.from_base64_pkcs8(cfg.GATEWAY_SIGNING_KEY) if cfg.GATEWAY_SIGNING_KEY else Signer.ephemeral_key()
    if signer.ephemeral:
        log.warning('GATEWAY_SIGNING_KEY not set: using an ephemeral signing key (development mode only)')
    log.info('punches are signed with key %s', signer.key_id)
    # Templates are sealed to a public key, so the gateway cannot read what it stores. A gateway.env from
    # before that still encrypts with the data key; nothing changes for it until TEMPLATE_SEALING_PUBLIC_KEY is set.
    if cfg.TEMPLATE_SEALING_PUBLIC_KEY:
        cipher = TemplateSealer.from_setting(cfg.TEMPLATE_SEALING_PUBLIC_KEY)
        if cfg.DATA_ENCRYPTION_KEY and origin.get('DATA_ENCRYPTION_KEY'):
            log.warning('gateway.env still holds DATA_ENCRYPTION_KEY, which the gateway no longer uses: remove it')
    elif cfg.DATA_ENCRYPTION_KEY:
        cipher = TemplateCipher.from_base64(cfg.DATA_ENCRYPTION_KEY)
        log.warning('templates are encrypted with the data key; set TEMPLATE_SEALING_PUBLIC_KEY (manage.py '
                    'template_sealing_key) so the gateway no longer needs it')
    else:
        cipher = None
        log.warning('TEMPLATE_SEALING_PUBLIC_KEY not set: biometric templates will be discarded, not stored')
    opts = dict(allow_dangerous_commands=cfg.GATEWAY_ALLOW_DANGEROUS_COMMANDS)
    if memory:
        # Development only: nothing is saved, and the simulator's terminal is pre-approved so it can be tried at once.
        store = MemoryStore(**opts)
        d = store.add_device('DEMO-01')
        store.mappings[f'{d.id}:1'] = 'demo-employee-1'
        log.warning('in-memory store with device DEMO-01 (PIN 1 mapped); nothing is saved')
    else:
        store = PostgresStore(**opts)
    archive = RawArchive(str(raw_archive_dir(cfg, origin)), retention_days=cfg.GATEWAY_RAW_RETENTION_DAYS)
    return Gateway(store=store, signer=signer, cipher=cipher, archive=archive,
                   max_clock_skew_min=cfg.GATEWAY_MAX_CLOCK_SKEW_MIN, max_punch_age_days=cfg.GATEWAY_PUNCH_MAX_AGE_DAYS,
                   trusted_proxies=parse_networks(cfg.GATEWAY_TRUSTED_PROXIES),
                   limiter=SourceLimiter(cfg.GATEWAY_RATE_LIMIT_PER_MIN, cfg.GATEWAY_FAILURE_LIMIT_PER_MIN))
