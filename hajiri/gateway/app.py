"""Device-facing gateway logic. The device is always the HTTP client.

  ZKTeco ADMS/PUSH (Appendix B):
    GET  /iclock/cdata?SN=..&options=all    handshake -> options block (approved devices only)
    POST /iclock/cdata?SN=..&table=ATTLOG   attendance records -> "OK: n"
    POST /iclock/cdata?SN=..&table=OPERLOG  operation log incl. FP/FACE/BIODATA template lines -> "OK: 1"
    GET  /iclock/getrequest?SN=..           command poll / heartbeat -> "C:id:CMD" lines or "OK"
    POST /iclock/devicecmd                  command results
    POST /iclock/fdata?SN=..&table=..       templates / photos
  Hikvision ISAPI listening host (Appendix C):
    POST /hikvision/event?sn=..             JSON or multipart AccessControllerEvent / heartbeat

Every device request is authenticated before anything it says is trusted ("Device authentication"): the device must be
registered, speak the protocol of the endpoint it calls, present its
key when it has one, and come from its bound source address. Unknown serials create nothing, and punches
outside the plausible window or on payroll-locked days are quarantined for HR instead of counted.

Framework-free: views.py turns a Django request into a GwRequest and the Response back. Deps are injected, so tests
run the same code against the in-memory store.
"""
from __future__ import annotations

import errno
import hashlib
import hmac
import ipaddress
import json
import logging
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field

from .adms import (
    build_options, direction_of, drift_seconds, parse_attlog, parse_device_cmd_results, parse_template_upload,
    verify_mode_of,
)
from .archive import RawArchive, safe_serial
from .hikvision import MAX_EVENT_BYTES, EventTooLarge, UnsupportedEventBody, extract_event_json, parse_hik_event
from .jsutil import iso_ms, js_trim, utc_ms, utc_parts
from hajiri.core.sealing import TemplateSealer

from .punch import (DeviceTimeError, NormalizedPunch, Signer, TemplateCipher, aad_hash, build_punch, canonical_event,
                    template_aad)
from .store import DeviceRecord, TemplateRecord, normalise_ip, source_in

log = logging.getLogger('hajiri.gateway')

TEMPLATE_TABLES = frozenset({'FINGERTMP', 'FACE', 'BIODATA', 'FP', 'ATTPHOTO', 'USERPIC', 'BIOPHOTO'})
#: Punches before 2020 or more than a day in the future are refused (device clock reset or badly wrong).
MIN_PUNCH_MS = utc_ms(2020, 1, 1)
MAX_FUTURE_MS = 24 * 3600_000
DEFAULT_SERVER_VERSION = 'hajiri-gw/0.1.0'
DEFAULT_PUNCH_MAX_AGE_DAYS = 35
#: The protocol each endpoint family serves: a Hikvision terminal can never use the ADMS endpoints, and
#: the other way round.
ADMS, ISAPI = 'adms', 'isapi'


def now_ms() -> int:
    """Date.now(); patched in tests that need a fixed clock."""
    return int(time.time() * 1000)


def affected_dates(punched_at_ms: int, local_date: str) -> list[str]:
    """Days a punch can change: its own date and, for a morning punch (before 12:00 Nepal time), the previous date,
    because a night shift or an overtime punch-out after midnight belongs to the day the shift started."""
    _, _, _, npt_hour = utc_parts(punched_at_ms + 345 * 60_000)
    if npt_hour >= 12:
        return [local_date]
    y, m, d = (int(x) for x in local_date.split('-'))
    return [iso_ms(utc_ms(y, m, d) - 86_400_000)[:10], local_date]


def redact_url(url: str) -> str:
    """Drop secrets from a logged URL: the Hikvision listening-host URL may carry ?key=."""
    return re.sub(r'([?&](?:key|token|password|pwd)=)[^&]*', r'\1[redacted]', url, flags=re.IGNORECASE)


_UNAVAILABLE_CODES = frozenset({'ECONNREFUSED', 'ECONNRESET', 'ETIMEDOUT', 'ENOTFOUND', 'EAI_AGAIN', '57P01', '57P02', '57P03',
                                '53300', '08000', '08003', '08006', '08001'})
_UNAVAILABLE_ERRNOS = frozenset({errno.ECONNREFUSED, errno.ECONNRESET, errno.ETIMEDOUT})


def is_storage_unavailable(e: BaseException) -> bool:
    """Connection and admin-shutdown errors: the terminal keeps the record buffered and retries."""
    seen: set[int] = set()
    cur: BaseException | None = e
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        code = getattr(cur, 'code', None) or getattr(cur, 'sqlstate', None) or getattr(cur, 'pgcode', None)
        if isinstance(code, str) and code in _UNAVAILABLE_CODES:
            return True
        if isinstance(cur, OSError) and cur.errno in _UNAVAILABLE_ERRNOS:
            return True
        msg = str(cur)
        if re.search(r'terminat|connection|timeout', msg, re.IGNORECASE) and not re.search(r'invalid', msg, re.IGNORECASE):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


@dataclass
class GwRequest:
    method: str
    path: str
    url: str                                  # path and query as received (for the request log)
    query: dict[str, list[str]]
    headers: dict[str, str]                   # lower-case names
    body: bytes = b''
    text: str = ''                            # decoded body for the /iclock routes
    source_ip: str = ''                       # the terminal's address (views.py; see Gateway.client_ip)

    def q(self, name: str) -> str | list[str] | None:
        v = self.query.get(name)
        if v is None:
            return None
        return v[0] if len(v) == 1 else list(v)

    def header(self, name: str) -> str | None:
        return self.headers.get(name.lower())


@dataclass
class GwResponse:
    status: int
    body: str | bytes
    content_type: str = 'text/plain; charset=utf-8'


def plain(body: str, status: int = 200) -> GwResponse:
    return GwResponse(status, body)


def _qstr(v) -> str:
    """String(v ?? ''): repeated query keys arrive as a list, which JS joins with commas."""
    if v is None:
        return ''
    return ','.join(v) if isinstance(v, list) else str(v)


def stamp_of(v) -> str | None:
    """ADMS cursors are echoed back in the handshake options block, so only plain digits are accepted (no line injection)."""
    return v if isinstance(v, str) and re.fullmatch(r'[0-9]{1,20}', v) else None


def version_of(v) -> str | None:
    """Firmware version strings are stored and shown to admins: printable and short."""
    return v if isinstance(v, str) and re.fullmatch(r'[A-Za-z0-9_.() -]{1,32}', v) else None


def serial_of(v) -> str | None:
    """Serial numbers: printable, bounded, no path or log tricks. Returns None when unacceptable."""
    sn = js_trim(_qstr(v))
    ok = sn and len(sn) <= 64 and re.fullmatch(r'[A-Za-z0-9_.:-]+', sn) and safe_serial(sn) != 'unknown'
    return sn if ok else None


@dataclass
class Counters:
    inserted: int = 0
    duplicate: int = 0
    near: int = 0
    unmapped: int = 0
    skewed: int = 0
    malformed: int = 0
    rejected: int = 0
    quarantined: int = 0

    def as_dict(self) -> dict:
        return dict(self.__dict__)


class SourceLimiter:
    """Per-source-address token buckets. Every request spends a token from a generous bucket and
    every refused request (unknown or unauthenticated device, unreadable or oversized body) one from a small bucket; a
    source that has emptied either gets 429 until it refills. Terminals poll every 10 seconds, so the defaults leave room
    for dozens of terminals behind one NAT address. Kept in memory per gateway process; past `max_sources` addresses the
    least recently seen one is forgotten, so the table cannot grow without bound."""

    def __init__(self, per_min: int = 600, failures_per_min: int = 60, max_sources: int = 10_000, clock=time.monotonic):
        self.per_min, self.failures_per_min, self.max_sources = per_min, failures_per_min, max_sources
        self._clock = clock
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, list[float]] = OrderedDict()   # source -> [requests, failures, last seen]

    def _bucket(self, source: str) -> list[float]:
        now = self._clock()
        b = self._buckets.get(source)
        if b is None:
            if len(self._buckets) >= self.max_sources:
                self._buckets.popitem(last=False)
            b = self._buckets[source] = [float(self.per_min), float(self.failures_per_min), now]
        else:
            elapsed = max(0.0, now - b[2])
            b[0] = min(float(self.per_min), b[0] + elapsed * self.per_min / 60)
            b[1] = min(float(self.failures_per_min), b[1] + elapsed * self.failures_per_min / 60)
            b[2] = now
            self._buckets.move_to_end(source)
        return b

    def allow(self, source: str) -> bool:
        with self._lock:
            b = self._bucket(source)
            if b[0] < 1 or b[1] < 1:
                return False
            b[0] -= 1
            return True

    def failed(self, source: str) -> None:
        with self._lock:
            b = self._bucket(source)
            b[1] = max(0.0, b[1] - 1)


def _log(level: int, fields: dict, msg: str) -> None:
    if log.isEnabledFor(level):
        log.log(level, '%s %s', msg, json.dumps(fields, default=str, ensure_ascii=False))


@dataclass
class Gateway:
    store: object
    signer: Signer
    server_version: str = DEFAULT_SERVER_VERSION
    #: Template sealing (TemplateSealer) or, on an older configuration, encryption with the data key
    #: (TemplateCipher); when absent, templates are discarded (never stored in plaintext).
    cipher: TemplateCipher | TemplateSealer | None = None
    archive: RawArchive = field(default_factory=lambda: RawArchive(None))
    max_clock_skew_min: int = 10
    #: Punches older than this are quarantined for HR review (GATEWAY_PUNCH_MAX_AGE_DAYS).
    max_punch_age_days: int = DEFAULT_PUNCH_MAX_AGE_DAYS
    #: Reverse proxies whose X-Forwarded-For is believed (GATEWAY_TRUSTED_PROXIES); empty: none.
    trusted_proxies: tuple = ()
    limiter: SourceLimiter = field(default_factory=SourceLimiter)
    #: Request lines (method, redacted URL, status) are logged when true, as pino-http did.
    request_log: bool = True
    _key_recorded: bool = field(default=False, init=False, repr=False)

    def __post_init__(self):
        # The archive's own deletions (GATEWAY_RAW_RETENTION_DAYS) are audited through the store's queue first.
        if self.archive.on_purge is None and hasattr(self.store, 'audit_archive'):
            self.archive.on_purge = lambda summary: self.store.audit_archive('raw_archive.purge', summary)

    @property
    def max_skew_ms(self) -> int:
        return self.max_clock_skew_min * 60_000

    @property
    def max_age_ms(self) -> int:
        return self.max_punch_age_days * 86_400_000

    def _touch_now(self):
        from hajiri.core.clock import now
        return now()

    def client_ip(self, remote_addr: str | None, forwarded_for: str | None = None) -> str:
        """The terminal's address. Only when the connection comes from a trusted proxy is X-Forwarded-For read, right
        to left, up to the first address that is not itself a trusted proxy (a client can prepend anything)."""
        ip = normalise_ip(remote_addr)
        if not self.trusted_proxies or not ip or not self._trusted(ip):
            return ip
        for hop in reversed([h for h in (forwarded_for or '').split(',') if h.strip()]):
            hop_ip = normalise_ip(hop)
            if not hop_ip:
                return ip
            if not self._trusted(hop_ip):
                return hop_ip
        return ip

    def _trusted(self, ip: str) -> bool:
        addr = ipaddress.ip_address(ip)
        return any(addr in net for net in self.trusted_proxies)

    def comm_key_ok(self, device: DeviceRecord, req: GwRequest) -> bool:
        """Per-device shared secret, enforced on every endpoint for any device that has one.
        Read from the x-device-key header, or from ?key= for firmware that can only put it in the URL (the Hikvision
        listening-host URL); request logs redact it. Compared constant-time against sha256(key)."""
        if not device.comm_key_hash:
            return True
        presented = req.header('x-device-key')
        if presented is None:
            key = req.q('key')
            presented = _qstr(key) if key is not None else ''
        if not presented:
            return False
        a = hashlib.sha256(presented.encode('utf-8')).hexdigest().encode()
        b = device.comm_key_hash.lower().encode('utf-8')
        return len(a) == len(b) and hmac.compare_digest(a, b)

    # ------------------------------------------------------------------ device authentication
    def _registration_open(self, device: DeviceRecord) -> bool:
        """A pending device may make contact only while an administrator's registration is open."""
        return device.pending_expires_ms is not None and device.pending_expires_ms > now_ms()

    def _source_ok(self, device: DeviceRecord, req: GwRequest) -> bool:
        """Source binding. A device with no binding yet (registered or approved before binding existed)
        is bound to the address of its first authenticated contact, which an administrator then confirms; from then on
        every other address is refused and logged, and audited and reported to HR at most once an hour per device."""
        ip = req.source_ip
        cidr = device.source_cidr
        if not cidr and ip and device.status != 'disabled':
            cidr = self.store.learn_source(device, ip)
            device.source_cidr = cidr
        if not cidr:
            return True      # disabled and never bound: nothing is accepted from it anyway
        if source_in(cidr, ip):
            return True
        alerted = self.store.record_source_refusal(device, ip or 'unknown')
        _log(logging.WARNING if alerted else logging.INFO, {'sn': device.serial_no, 'sourceIp': ip, 'bound': cidr},
             'request from outside the device binding refused')
        return False

    def device_for(self, sn: str | None, req: GwRequest, protocol: str) -> tuple[DeviceRecord | None, GwResponse | None]:
        """The registered device a request names, authenticated, or the refusal to send.
        Unknown serials, and pending registrations that have expired, are refused without creating anything."""
        device = self.store.get_device(sn) if sn else None
        if device is None or (device.status == 'pending' and not self._registration_open(device)):
            _log(logging.INFO, {'sn': sn, 'sourceIp': req.source_ip, 'protocol': protocol},
                 'request for an unregistered serial refused (register the terminal on the Devices page first)')
            return None, plain('ERROR: device not registered', 403)
        if device.protocol != protocol:
            _log(logging.WARNING, {'sn': sn, 'protocol': device.protocol, 'endpoint': protocol},
                 'device used the endpoint of another protocol; refused')
            return None, plain('ERROR: wrong protocol for this device', 403)
        if not self.comm_key_ok(device, req):
            _log(logging.WARNING, {'sn': sn}, 'device key missing or wrong')
            return None, plain('ERROR: device key rejected', 403)
        if not self._source_ok(device, req):
            return None, plain('ERROR: source address not allowed for this device', 403)
        return device, None

    # ------------------------------------------------------------------ operational
    def health(self) -> dict:
        return {'ok': True, 'signer': 'ephemeral' if self.signer.ephemeral else 'configured',
                'templates': 'sealed' if self.sealed else ('encrypted' if self.cipher else 'discarded')}

    @property
    def sealed(self) -> bool:
        return isinstance(self.cipher, TemplateSealer)

    # ------------------------------------------------------------------ shared ingest
    def ingest(self, device: DeviceRecord, base: NormalizedPunch, tz_offset_min: int, c: Counters) -> NormalizedPunch | None:
        """Shared ingest for every vendor: normalise, sign, dedupe, store, queue recompute. A punch that cannot be
        trusted as it stands is quarantined for HR instead: more than the skew window in the future, older
        than the backlog window, or on a day payroll has locked. Quarantined punches are not in punch_event, so nothing
        counts them until HR accepts them."""
        try:
            punch = build_punch(base, tz_offset_min, self.signer)
        except DeviceTimeError:
            c.malformed += 1
            return None
        # Checked at ingestion: never store a punch whose signature would not verify later.
        if not self.signer.verify(canonical_event(punch), punch.gateway_signature):
            raise RuntimeError('the signature on a new punch does not verify; nothing was stored')
        if not self._key_recorded:
            self.store.record_signing_key(self.signer.key_id, self.signer.public_key_b64)
            self._key_recorded = True
        now = now_ms()
        skew = punch.punched_at_ms - now
        # A reset clock (factory 2000-01-01) or one days ahead cannot be a real punch; storing it would put attendance
        # on the wrong day. Rejected outright (the raw archive keeps the line).
        if punch.punched_at_ms < MIN_PUNCH_MS or skew > MAX_FUTURE_MS:
            c.rejected += 1
            return None
        punch.employee_id, locked = self.store.resolve_for_punch(device, base.device_user_pin, punch.local_date)
        if not punch.employee_id:
            c.unmapped += 1
        reason, detail = None, {}
        if skew > self.max_skew_ms:
            punch.raw = {**punch.raw, 'clockSkew': True, 'clockSkewMs': skew}
            reason, detail = 'future', {'skewMs': skew}
            c.skewed += 1
        elif -skew > self.max_age_ms:
            reason, detail = 'stale', {'ageMs': -skew, 'maxAgeDays': self.max_punch_age_days}
        elif locked:
            reason = 'locked'
        if reason:
            outcome = self.store.quarantine_punch(punch, device.company_id, reason, detail)
            if outcome == 'quarantined':
                c.quarantined += 1
            elif outcome == 'duplicate':
                c.duplicate += 1
            else:
                c.near += 1
            return punch
        outcome = self.store.insert_punch(punch)
        if outcome == 'inserted':
            c.inserted += 1
            if punch.employee_id:
                for d in affected_dates(punch.punched_at_ms, punch.local_date):
                    self.store.enqueue_recompute(punch.employee_id, d, f'punch:{device.vendor}')
        elif outcome == 'duplicate':
            c.duplicate += 1
        else:
            c.near += 1
        return punch

    def store_templates(self, device: DeviceRecord, table: str, body: str) -> dict:
        """Encrypt and store template uploads; discard photos; never log bodies."""
        parsed = parse_template_upload(table, body)
        stored = discarded = no_consent = 0
        for t in parsed.templates:
            if not self.cipher or not t.valid:
                discarded += 1
                continue
            # A template is kept only for a mapped employee with an active consent for that modality; after a
            # withdrawal (or before consent is given) the device's upload is dropped. The raw archive never holds
            # the template either: its value is removed before the body is written (archive.redact).
            employee_id = self.store.resolve_employee(device.id, t.pin, iso_ms(now_ms())[:10])
            consent_id = self.store.active_consent_id(employee_id, t.modality) if employee_id else None
            if not employee_id or not consent_id:
                discarded += 1
                no_consent += 1
                continue
            aad = template_aad(employee_id, t.modality)
            self.store.insert_template(TemplateRecord(
                device_id=device.id, device_user_pin=t.pin, employee_id=employee_id, modality=t.modality,
                vendor_format=t.vendor_format, ciphertext=self.cipher.encrypt(t.template_b64, aad),
                key_version=self.cipher.key_version, aad_hash=aad_hash(aad), consent_id=consent_id))
            stored += 1
        if no_consent:
            _log(logging.WARNING, {'sn': device.serial_no, 'count': no_consent},
                 'templates discarded: no active biometric consent for the mapped employee')
        if parsed.templates and not self.cipher:
            _log(logging.WARNING, {'sn': device.serial_no, 'count': len(parsed.templates)},
                 'templates discarded: TEMPLATE_SEALING_PUBLIC_KEY not configured')
        _log(logging.INFO, {'sn': device.serial_no, 'table': table, 'stored': stored, 'discarded': discarded,
                            'photos': parsed.photos, 'users': parsed.users, 'unknown': parsed.unknown}, 'template upload')
        return {'stored': stored, 'discarded': discarded, 'templates': parsed.templates, 'photos': parsed.photos,
                'users': parsed.users, 'unknown': parsed.unknown}

    def _record_drift(self, sn: str, newest: str, tz_offset_min: int) -> None:
        drift = drift_seconds(newest, tz_offset_min, now_ms())
        if drift > -600:
            self.store.touch(sn, clock_drift_sec=drift)
        if abs(drift) > 60 and drift > -600:
            _log(logging.WARNING, {'sn': sn, 'driftSec': drift}, 'device clock drift above 60 s')

    # ------------------------------------------------------------------ ZKTeco ADMS
    def cdata_get(self, req: GwRequest) -> GwResponse:
        sn = serial_of(req.q('SN'))
        if not sn:
            return plain('ERROR: SN required', 400)
        push_version = version_of(req.q('pushver'))
        device, refusal = self.device_for(sn, req, ADMS)
        if refusal:
            return refusal
        t = self._touch_now()
        self.store.touch(sn, last_seen_at=t, last_handshake_at=t, push_version=push_version, last_source_ip=req.source_ip or None)
        # Not approved: acknowledge so the device keeps polling, but send no options and accept no data.
        if device.status != 'active':
            return plain('OK')
        return plain(build_options(sn, attlog_stamp=device.attlog_stamp, oplog_stamp=device.oplog_stamp,
                                   server_version=self.server_version))

    def _approved(self, req: GwRequest, sn: str | None) -> tuple[DeviceRecord | None, GwResponse | None]:
        """An authenticated, active ADMS device, or the refusal."""
        device, refusal = self.device_for(sn, req, ADMS)
        if refusal:
            return None, refusal
        if device.status != 'active':
            return None, plain('ERROR: device not approved', 403)
        return device, None

    def cdata_post(self, req: GwRequest) -> GwResponse:
        sn = serial_of(req.q('SN'))
        table = _qstr(req.q('table')).upper()[:32]
        body = req.text
        device, refusal = self._approved(req, sn)
        if refusal:
            _log(logging.WARNING, {'sn': sn, 'table': table}, 'data from an unapproved or unauthenticated device rejected')
            return refusal
        self.archive.append(sn, f'cdata:{table or "none"}', body)
        self.store.touch(sn, last_seen_at=self._touch_now(), last_source_ip=req.source_ip or None)

        if table == 'ATTLOG':
            parsed = parse_attlog(body)
            c = Counters()
            newest = ''
            for r in parsed.records:
                self.ingest(device, NormalizedPunch(
                    device_id=device.id, device_sn=sn, vendor=device.vendor, device_user_pin=r.pin, employee_id=None,
                    device_local_time=r.device_local_time, direction=direction_of(r.status_code),
                    verify_mode=verify_mode_of(r.verify_code), source=device.vendor,
                    raw={'line': r.line, 'statusCode': r.status_code, 'verifyCode': r.verify_code, 'workcode': r.workcode},
                ), device.tz_offset_min, c)
                if r.device_local_time > newest:
                    newest = r.device_local_time
            stamp = stamp_of(req.q('Stamp'))
            if stamp:
                self.store.touch(sn, attlog_stamp=stamp)
            if newest and c.inserted > 0:
                # Only fresh (non-buffered) records say anything about the clock; buffered replays are old by definition.
                self._record_drift(sn, newest, device.tz_offset_min)
            _log(logging.INFO, {'sn': sn, 'records': len(parsed.records), **c.as_dict(),
                                'malformed': len(parsed.malformed) + c.malformed}, 'ATTLOG')
            if parsed.malformed:
                _log(logging.WARNING, {'sn': sn, 'malformed': parsed.malformed[:5]}, 'malformed ATTLOG lines skipped')
            if c.quarantined:
                _log(logging.WARNING, {'sn': sn, 'quarantined': c.quarantined},
                     'punches quarantined for HR review (outside the time window or on a locked day)')
            return plain(f'OK: {len(parsed.records)}')

        if table == 'OPERLOG':
            stamp = stamp_of(req.q('OpStamp'))
            if stamp:
                self.store.touch(sn, oplog_stamp=stamp)
            self.store_templates(device, table, body)
            return plain('OK: 1')

        if table in TEMPLATE_TABLES:
            self.store_templates(device, table, body)
            return plain('OK: 1')

        _log(logging.INFO, {'sn': sn, 'table': table, 'bytes': len(body)}, 'unhandled cdata table acknowledged')
        return plain('OK: 1')

    def getrequest(self, req: GwRequest) -> GwResponse:
        """Command poll. Commands go only to the authenticated device at its bound address, each delivery with a fresh
        nonce as its id."""
        sn = serial_of(req.q('SN'))
        device, refusal = self.device_for(sn, req, ADMS)
        if refusal:
            return plain('ERROR: unknown device', 404) if refusal.body == 'ERROR: device not registered' else refusal
        self.store.touch(sn, last_seen_at=self._touch_now(), last_source_ip=req.source_ip or None)
        if device.status != 'active':
            return plain('OK')
        cmds = self.store.pop_queued_commands(device.id)
        if not cmds:
            return plain('OK')
        return plain('\n'.join(f"C:{c['id']}:{c['command']}" for c in cmds) + '\n')

    def devicecmd(self, req: GwRequest) -> GwResponse:
        """Command results. Accepted only from the authenticated, approved device at its bound address, and only when
        the id echoes the nonce of that device's latest delivery; anything else is ignored."""
        sn = serial_of(req.q('SN'))
        body = req.text
        device, refusal = self._approved(req, sn)
        if refusal:
            return refusal
        self.archive.append(sn, 'devicecmd', body)
        self.store.touch(sn, last_seen_at=self._touch_now(), last_source_ip=req.source_ip or None)
        for r in parse_device_cmd_results(body):
            matched = self.store.ack_command(device.id, r['id'], r['returnCode'])
            _log(logging.INFO if matched else logging.WARNING, {'sn': sn, **r, 'matched': matched},
                 'device command result' if matched else 'device command result for no delivered command ignored')
        return plain('OK')

    def fdata(self, req: GwRequest) -> GwResponse:
        sn = serial_of(req.q('SN'))
        table = _qstr(req.q('table')).upper()[:32]
        body = req.text
        device, refusal = self._approved(req, sn)
        if refusal:
            return refusal
        self.archive.append(sn, f'fdata:{table or "none"}', body)
        self.store.touch(sn, last_seen_at=self._touch_now(), last_source_ip=req.source_ip or None)
        self.store_templates(device, table, body)
        return plain('OK')

    # ------------------------------------------------------------------ Hikvision ISAPI listening host
    def hikvision_event(self, req: GwRequest) -> GwResponse:
        """When the listening-host URL names the terminal (?sn=, the documented set-up), it is authenticated before
        its body is parsed at all. Otherwise the serial is read from the event, which is capped at MAX_EVENT_BYTES and
        parsed in linear time, and the device is authenticated straight after."""
        body = req.body
        content_type = req.header('content-type') or ''
        if not re.search(r'multipart/', content_type, re.IGNORECASE) and len(body) > MAX_EVENT_BYTES:
            return plain('ERROR: event too large', 413)
        sn = serial_of(req.q('sn'))
        device = None
        if sn:
            device, refusal = self.device_for(sn, req, ISAPI)
            if refusal:
                return refusal
        payload = extract_event_json(body, content_type)
        ev = parse_hik_event(payload if payload is not None else {})
        if device is None:
            sn = serial_of(ev.serial_no) if ev.serial_no else None
            if not sn:
                return plain('ERROR: serial number required (use ?sn=)', 400)
            device, refusal = self.device_for(sn, req, ISAPI)
            if refusal:
                return refusal
        if device.status != 'active':
            self.store.touch(sn, last_seen_at=self._touch_now(), last_source_ip=req.source_ip or None)
            return plain('ERROR: device not approved', 403)
        # Archived and marked seen only once authenticated (unknown or unauthenticated senders could otherwise fill the disk).
        self.archive.append(sn, 'hikvision', body)
        self.store.touch(sn, last_seen_at=self._touch_now(), last_source_ip=req.source_ip or None)
        if ev.kind == 'heartbeat':
            return plain('OK')
        if ev.kind != 'attendance' or not ev.pin or not ev.device_local_time:
            _log(logging.DEBUG, {'sn': sn, 'major': ev.major, 'minor': ev.minor, 'xml': ev.raw.get('fromXml') is True},
                 'non-attendance event ignored')
            return plain('OK')
        c = Counters()
        tz = ev.tz_offset_min if ev.tz_offset_min is not None else device.tz_offset_min
        self.ingest(device, NormalizedPunch(
            device_id=device.id, device_sn=sn, vendor=device.vendor, device_user_pin=ev.pin, employee_id=None,
            device_local_time=ev.device_local_time, direction=ev.direction, verify_mode=ev.verify_mode,
            source=device.vendor, raw=ev.raw), tz, c)
        if c.inserted > 0:
            self._record_drift(sn, ev.device_local_time, tz)
        _log(logging.INFO, {'sn': sn, **c.as_dict()}, 'hikvision event')
        return plain('OK')

    # ------------------------------------------------------------------ errors
    def error_response(self, exc: BaseException, path: str) -> GwResponse:
        """Devices must get plain text, never an HTML error page."""
        if isinstance(exc, BodyTooLarge):
            return plain('ERROR: body too large', 413)
        if isinstance(exc, EventTooLarge):
            return plain('ERROR: event too large', 413)
        if isinstance(exc, UnsupportedEventBody):
            return plain('ERROR: event body must be JSON or XML', 400)
        if is_storage_unavailable(exc):
            _log(logging.ERROR, {'code': getattr(exc, 'code', None) or getattr(exc, 'sqlstate', None), 'path': path},
                 'storage unavailable')
            return plain('ERROR: storage unavailable, retry later', 503)
        log.error('gateway error %s', json.dumps({'path': path}), exc_info=exc)
        return plain('ERROR', 500)

    def log_request(self, req: GwRequest, status: int) -> None:
        """Request logs carry method and path only: the Hikvision device key travels in the query string or the
        x-device-key header, so the URL is redacted and headers are never logged."""
        if not self.request_log or req.url.startswith('/iclock/getrequest') or req.url == '/health':
            return
        _log(logging.INFO, {'req': {'method': req.method, 'url': redact_url(req.url)}, 'res': {'statusCode': status}},
             'request completed')


class BodyTooLarge(Exception):
    """entity.too.large in the TS body parsers."""


class BodyUnreadable(Exception):
    """Unsupported charset or content encoding (body-parser's 415s, which the TS error handler answers with 500)."""


