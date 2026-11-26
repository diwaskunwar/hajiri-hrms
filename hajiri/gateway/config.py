"""Gateway environment (port of the TS gateway's config). Read from the process environment, which Django settings have
already filled from .env, plus the gateway's own gateway.env."""
from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass

from rest_framework import serializers

from hajiri.core.validation import choice_message

LOG_LEVELS = ('fatal', 'error', 'warn', 'info', 'debug', 'trace')


@dataclass(frozen=True)
class GatewayConfig:
    PORT: int = 8080
    DATABASE_URL: str | None = None
    LOG_LEVEL: str = 'info'
    GATEWAY_SIGNING_KEY: str | None = None
    #: Explicit development mode: the gateway may start without GATEWAY_SIGNING_KEY (a throwaway key).
    GATEWAY_DEV_MODE: bool = False
    #: The public key biometric templates are sealed to ('<version>:<base64>', manage.py template_sealing_key): the
    #: gateway can store templates without being able to read them (hajiri.core.sealing).
    TEMPLATE_SEALING_PUBLIC_KEY: str | None = None
    #: Before TEMPLATE_SEALING_PUBLIC_KEY: the API's data key (base64 of 32 bytes), used to encrypt templates when no
    #: public key is set, so an older gateway.env keeps working. Neither: templates are discarded, never stored in plaintext.
    DATA_ENCRYPTION_KEY: str | None = None
    #: Punches further than this in the future are quarantined for HR review, flagged clockSkew.
    GATEWAY_MAX_CLOCK_SKEW_MIN: int = 10
    #: Punches older than this are quarantined for HR review. Longer than the longest outage a terminal
    #: may buffer through, so a normal backlog after an outage is still counted without anyone's action.
    GATEWAY_PUNCH_MAX_AGE_DAYS: int = 35
    #: Reverse proxies (comma-separated addresses or networks) whose X-Forwarded-For names the terminal's address.
    #: Empty: the connecting address is the terminal's (source binding).
    GATEWAY_TRUSTED_PROXIES: str = ''
    #: Requests per minute from one source address, and refused requests per minute, before it gets 429.
    GATEWAY_RATE_LIMIT_PER_MIN: int = 600
    GATEWAY_FAILURE_LIMIT_PER_MIN: int = 60
    #: Raw request archive directory ("raw payload archive").
    GATEWAY_RAW_DIR: str = 'data/raw'
    #: Day files of the raw archive older than this many days are deleted by the gateway, once a day, after an audit
    #: entry. 0, the default, keeps them: preview with `manage.py raw_archive purge --keep-days N` first.
    GATEWAY_RAW_RETENTION_DAYS: int = 0
    #: CLEAR DATA / firmware commands are refused unless explicitly enabled. SHELL is always refused.
    GATEWAY_ALLOW_DANGEROUS_COMMANDS: bool = False


class PositiveIntEnv(serializers.Field):
    """z.coerce.number().int().positive(): Number('') is 0, so an empty value is "too small"."""
    default_error_messages = {
        'nan': 'Invalid input: expected number, received NaN',
        'int': 'Invalid input: expected int, received number',
        'small': 'Too small: expected number to be >0',
    }

    def to_internal_value(self, data) -> int:
        s = str(data).strip()
        try:
            n = float(s) if s else 0.0
        except ValueError:
            self.fail('nan')
        if not n.is_integer():
            self.fail('int')
        if n <= 0:
            self.fail('small')
        return int(n)

    def to_representation(self, value):
        return value


class DaysEnv(serializers.Field):
    """A whole number of days; empty means 0 (off)."""

    def to_internal_value(self, data) -> int:
        s = str(data).strip()
        if not s:
            return 0
        if not s.isascii() or not s.isdigit() or len(s) > 5:
            raise serializers.ValidationError('expected a whole number of days (0: off)')
        return int(s)

    def to_representation(self, value):
        return value


def _text(**kw) -> serializers.CharField:
    """An env string as given (no trimming); unset means the default."""
    return serializers.CharField(required=False, trim_whitespace=False, **kw)


class GatewayEnv(serializers.Serializer):
    """The gateway's environment, with the TS gateway's (zod) messages."""
    PORT = PositiveIntEnv(required=False, default=8080)
    LOG_LEVEL = serializers.ChoiceField(LOG_LEVELS, required=False, default='info', error_messages={
        'invalid_choice': choice_message(LOG_LEVELS), 'blank': choice_message(LOG_LEVELS)})
    DATABASE_URL = _text(error_messages={'blank': 'Too small: expected string to have >=1 characters'})
    GATEWAY_SIGNING_KEY = _text(allow_blank=True)
    GATEWAY_DEV_MODE = serializers.ChoiceField(('true', 'false'), required=False, default='false', error_messages={
        'invalid_choice': choice_message(('true', 'false')), 'blank': choice_message(('true', 'false'))})
    TEMPLATE_SEALING_PUBLIC_KEY = _text(allow_blank=True)
    DATA_ENCRYPTION_KEY = _text(min_length=40, error_messages={
        'min_length': 'Too small: expected string to have >=40 characters',
        'blank': 'Too small: expected string to have >=40 characters'})
    GATEWAY_MAX_CLOCK_SKEW_MIN = PositiveIntEnv(required=False, default=10)
    GATEWAY_PUNCH_MAX_AGE_DAYS = PositiveIntEnv(required=False, default=35)
    GATEWAY_TRUSTED_PROXIES = _text(allow_blank=True, default='')
    GATEWAY_RATE_LIMIT_PER_MIN = PositiveIntEnv(required=False, default=600)
    GATEWAY_FAILURE_LIMIT_PER_MIN = PositiveIntEnv(required=False, default=60)
    GATEWAY_RAW_DIR = _text(allow_blank=True, default='data/raw')
    GATEWAY_RAW_RETENTION_DAYS = DaysEnv(required=False, default=0)
    GATEWAY_ALLOW_DANGEROUS_COMMANDS = serializers.ChoiceField(('true', 'false'), required=False, default='false', error_messages={
        'invalid_choice': choice_message(('true', 'false')), 'blank': choice_message(('true', 'false'))})

    def validate_TEMPLATE_SEALING_PUBLIC_KEY(self, value: str) -> str:
        from hajiri.core.sealing import PUBLIC_KEY_RE
        if value and not PUBLIC_KEY_RE.match(value):
            raise serializers.ValidationError("expected '<version>:<base64 of 32 bytes>' (manage.py template_sealing_key)")
        return value

    def validate_GATEWAY_TRUSTED_PROXIES(self, value: str) -> str:
        try:
            parse_networks(value)
        except ValueError:
            raise serializers.ValidationError('Invalid input: expected comma-separated IP addresses or networks')
        return value


def parse_networks(value: str) -> tuple:
    """'10.0.0.1, 192.168.0.0/24' -> (IPv4Network('10.0.0.1/32'), IPv4Network('192.168.0.0/24'))."""
    return tuple(ipaddress.ip_network(part.strip(), strict=False) for part in (value or '').split(',') if part.strip())


def load_config(env: dict | None = None) -> GatewayConfig:
    env = dict(os.environ if env is None else env)
    form = GatewayEnv(data={k: env[k] for k in GatewayEnv._declared_fields if k in env})
    if not form.is_valid():
        issues = [f'{name}: {msg}' for name, msgs in form.errors.items() for msg in msgs]
        raise ValueError(f'Invalid environment: {"; ".join(issues)}')
    v = form.validated_data
    return GatewayConfig(
        PORT=v['PORT'], DATABASE_URL=v.get('DATABASE_URL'), LOG_LEVEL=v['LOG_LEVEL'],
        GATEWAY_SIGNING_KEY=v.get('GATEWAY_SIGNING_KEY'), GATEWAY_DEV_MODE=v['GATEWAY_DEV_MODE'] == 'true',
        TEMPLATE_SEALING_PUBLIC_KEY=v.get('TEMPLATE_SEALING_PUBLIC_KEY') or None, DATA_ENCRYPTION_KEY=v.get('DATA_ENCRYPTION_KEY'),
        GATEWAY_MAX_CLOCK_SKEW_MIN=v['GATEWAY_MAX_CLOCK_SKEW_MIN'], GATEWAY_PUNCH_MAX_AGE_DAYS=v['GATEWAY_PUNCH_MAX_AGE_DAYS'],
        GATEWAY_TRUSTED_PROXIES=v['GATEWAY_TRUSTED_PROXIES'], GATEWAY_RATE_LIMIT_PER_MIN=v['GATEWAY_RATE_LIMIT_PER_MIN'],
        GATEWAY_FAILURE_LIMIT_PER_MIN=v['GATEWAY_FAILURE_LIMIT_PER_MIN'],
        GATEWAY_RAW_DIR=v['GATEWAY_RAW_DIR'], GATEWAY_RAW_RETENTION_DAYS=v['GATEWAY_RAW_RETENTION_DAYS'],
        GATEWAY_ALLOW_DANGEROUS_COMMANDS=v['GATEWAY_ALLOW_DANGEROUS_COMMANDS'] == 'true',
    )


#: The keys the gateway reads (GatewayConfig fields plus NODE_ENV for the production start-up check).
GATEWAY_KEYS = tuple(GatewayConfig.__dataclass_fields__) + ('NODE_ENV',)


def gateway_env_files() -> list:
    """The gateway's own env file, gateway.env (PORT=8080, GATEWAY_SIGNING_KEY,
    the shared DATA_ENCRYPTION_KEY ...)."""
    from django.conf import settings
    return [settings.BASE_DIR / 'gateway.env']


def _web_env_files() -> list:
    from django.conf import settings
    return [settings.BASE_DIR / '.env']


def gateway_environ(environ: dict | None = None, files: list | None = None, web_files: list | None = None) -> tuple[dict, dict]:
    """The gateway's environment: the process environment plus gateway.env (dotenv never overrides a variable
    the process already has).

    Django settings have already copied .env into os.environ; those values belong to the web
    app (PORT there is the API's port), so for the gateway's keys a value from the gateway's own env file wins over
    one that only came from a web env file, and a web-only PORT is dropped so the gateway keeps its 8080 default.
    Returns (env, origin) where origin maps a key taken from a gateway env file to that file's directory."""
    from dotenv import dotenv_values
    env = dict(os.environ if environ is None else environ)
    web: dict[str, str] = {}
    for f in reversed(web_files if web_files is not None else _web_env_files()):
        if f.is_file():
            web.update({k: v for k, v in dotenv_values(f).items() if v is not None})
    from_web_file = {k for k in GATEWAY_KEYS if k in env and k in web and env[k] == web[k]}
    origin: dict[str, object] = {}
    for f in reversed(files if files is not None else gateway_env_files()):
        if not f.is_file():
            continue
        for k, v in dotenv_values(f).items():
            if k in GATEWAY_KEYS and v is not None and (k not in env or k in from_web_file or k in origin):
                env[k] = v
                origin[k] = f.parent
    if 'PORT' in from_web_file and 'PORT' not in origin:
        env.pop('PORT', None)
    return env, origin
