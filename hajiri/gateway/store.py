"""Gateway storage: the Store contract, an in-memory store (tests, simulator, no-database demo) and the PostgreSQL store
that shares the API's schema through the Django ORM.
"""
from __future__ import annotations

import ipaddress
import logging
import re
import secrets
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from django.db import IntegrityError, connections, transaction
from django.db.models import BigIntegerField, Case, Exists, F, OuterRef, Q, Subquery, TextField, Value, When
from django.db.models.functions import Now
from psycopg import errors as psycopg_errors

from hajiri.db.models import (
    AttendanceDay, BiometricTemplate, BranchDeviceUser, ConsentRecord, Device, DeviceCommand, DeviceUserMap, PayrollPeriod,
    PunchEvent, PunchQuarantine, RecomputeQueue,
)

from .jsutil import dt_from_ms, ms_from_dt
from .punch import NormalizedPunch

log = logging.getLogger('hajiri.gateway')

#: Two records for the same device and PIN this close together are one punch, whatever the verify mode.
NEAR_DUPLICATE_WINDOW_MS = 5_000
COMMAND_ACK_TIMEOUT_MS = 10 * 60_000
COMMAND_MAX_ATTEMPTS = 2
#: A refused source is audited and HR is told at most once an hour per device, whatever the address: an attacker
#: rotating addresses cannot flood HR's notifications or the audit log.
REFUSAL_ALERT_INTERVAL = timedelta(hours=1)


class CommandRefused(ValueError):
    """A device command that may not be queued (Error in the TS)."""


@dataclass
class DeviceRecord:
    id: str
    serial_no: str
    vendor: str = 'zkteco'
    protocol: str = 'adms'
    status: str = 'active'            # pending | active | disabled
    tz_offset_min: int = 345
    attlog_stamp: str = '0'
    oplog_stamp: str = '0'
    #: sha256 hex of a per-device shared secret; when set, the device must present it on every endpoint.
    comm_key_hash: str | None = None
    # DeviceTouch fields (only the in-memory store keeps them on the record)
    last_seen_at: datetime | None = None
    last_handshake_at: datetime | None = None
    push_version: str | None = None
    fw_version: str | None = None
    clock_drift_sec: int | None = None
    #: The company that owns the terminal (None until HR approves it).
    company_id: str | None = None
    #: The address or network the terminal must push from; None until learned or set by an administrator.
    source_cidr: str | None = None
    #: An administrator confirmed (or set) the binding; a binding learned from the first contact is not confirmed.
    source_confirmed: bool = False
    #: A pending registration accepts the terminal's first contact until then (epoch ms); None: never.
    pending_expires_ms: int | None = None
    last_source_ip: str | None = None


TOUCH_FIELDS = ('last_seen_at', 'last_handshake_at', 'push_version', 'fw_version', 'attlog_stamp', 'oplog_stamp',
                'clock_drift_sec', 'last_source_ip')


def normalise_ip(value: str | None) -> str:
    """A request's source address as text: IPv4-mapped IPv6 (::ffff:10.0.0.5) becomes the IPv4 address and an IPv6 zone
    is dropped. Returns '' for anything that is not an address."""
    try:
        addr = ipaddress.ip_address((value or '').strip().split('%', 1)[0])
    except ValueError:
        return ''
    if addr.version == 6 and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return str(addr)


def normalise_cidr(value: str) -> str:
    """'10.0.0.5' -> '10.0.0.5/32', '10.0.0.7/24' -> '10.0.0.0/24'; ValueError when it is not an address or network."""
    net = ipaddress.ip_network(str(value).strip(), strict=False)
    if net.version == 6 and net.prefixlen == 128 and net.network_address.ipv4_mapped:
        net = ipaddress.ip_network(f'{net.network_address.ipv4_mapped}/32')
    return str(net)


def source_in(cidr: str | None, ip: str | None) -> bool:
    """Whether an address lies inside a bound address or network."""
    if not cidr or not ip:
        return False
    try:
        return ipaddress.ip_address(normalise_ip(ip)) in ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        return False


def host_cidr(ip: str) -> str:
    """The single-address network for a source address (/32 or /128)."""
    return normalise_cidr(ip)


@dataclass
class TemplateRecord:
    device_id: str
    device_user_pin: str
    employee_id: str | None
    modality: str
    vendor_format: str
    ciphertext: bytes
    key_version: int
    aad_hash: str
    #: The employee's active biometric consent the template was stored under.
    consent_id: str | None = None


# Characters a terminal might ignore but a regex would not see: controls, zero-width and BOM.
_INVISIBLE = re.compile('[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F\u200B-\u200F\u2060\uFEFF]')

#: Every command Hajiri may queue for a terminal: the web API's COMMANDS, the PIN sync the devices page
#: queues, the reconcile query, and CLEAR DATA for disposal. The device_command_allowed CHECK in migration 0007 is the
#: same expression (a test keeps the two identical), so a future code path that skips this function is refused by the
#: database as well. Anything else (SHELL, firmware and file transfer, option changes, multi-line text) is refused.
COMMAND_ALLOW_LIST = (r'^(CHECK|INFO|REBOOT|LOG|CLEAR LOG|CLEAR DATA|DATA QUERY USERINFO'
                      r'|DATA UPDATE USERINFO PIN=[A-Za-z0-9]{1,24}\tName=[^\t\r\n]{0,24}(\tPri=0)?'
                      r'|DATA QUERY ATTLOG StartTime=[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}'
                      r'\tEndTime=[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2})$')
_ALLOWED = re.compile(COMMAND_ALLOW_LIST.replace('$', '\\Z'))
#: On the allow-list, but wipes the terminal: delivered only with GATEWAY_ALLOW_DANGEROUS_COMMANDS=true.
_DANGEROUS = frozenset({'CLEAR DATA'})


def assert_allowed_command(command: str, allow_dangerous: bool = False) -> None:
    """Command allow-list. The command is matched as it would be sent, character for
    character, so an invisible or control character makes it unknown rather than being stripped and let through. A
    command may never contain a line break: the poll response is newline-delimited, so an embedded newline would
    smuggle a second command past every check. SHELL is remote code execution and is never emitted; CLEAR DATA wipes the
    terminal and needs the explicit opt-in."""
    if '\r' in command or '\n' in command:
        raise CommandRefused('commands must be a single line')
    if len(command.encode('utf-16-le')) // 2 > 4096:
        raise CommandRefused('command too long')
    visible = _INVISIBLE.sub('', command)
    if not visible.strip():
        raise CommandRefused('empty command')
    if re.match(r'\s*SHELL', visible, re.IGNORECASE):
        raise CommandRefused('SHELL commands are forbidden')
    if not _ALLOWED.match(command):
        raise CommandRefused('dangerous or unknown command refused: it is not on the command allow-list')
    if command in _DANGEROUS and not allow_dangerous:
        raise CommandRefused('dangerous command refused (set GATEWAY_ALLOW_DANGEROUS_COMMANDS=true to allow)')


def is_allowed_command(command: str, allow_dangerous: bool = False) -> bool:
    try:
        assert_allowed_command(command, allow_dangerous)
    except CommandRefused:
        return False
    return True


def new_nonce() -> int:
    """The command id sent with one delivery: random, positive and within a signed 32-bit integer, which is what
    terminals echo back. Guessing it blind is one chance in two billion per try."""
    return secrets.randbelow(2_147_483_646) + 1


@dataclass
class MemoryCommand:
    id: int
    device_id: str
    command: str
    status: str = 'queued'           # queued | sent | acked | failed
    return_code: int | None = None
    attempts: int = 0
    sent_at_ms: int | None = None
    nonce: int | None = None


@dataclass
class QuarantinedPunch:
    punch: NormalizedPunch
    company_id: str | None
    reason: str                      # future | stale | locked
    detail: dict = field(default_factory=dict)
    status: str = 'pending'


def _now_dt() -> datetime:
    from hajiri.core.clock import now
    return now()


def _near(a_ms: int, b_ms: int) -> bool:
    return abs(a_ms - b_ms) <= NEAR_DUPLICATE_WINDOW_MS


class MemoryStore:
    """In-memory store for tests and simulator runs."""

    def __init__(self, allow_dangerous_commands: bool = False):
        self.allow_dangerous_commands = allow_dangerous_commands
        self.devices: dict[str, DeviceRecord] = {}
        self.punches: list[NormalizedPunch] = []
        self.quarantine: list[QuarantinedPunch] = []
        self.templates: list[TemplateRecord] = []
        self.recompute_queue: list[dict] = []
        self.mappings: dict[str, str] = {}      # f'{device_id}:{pin}' -> employee_id
        self.signing_keys: dict[str, str] = {}  # key id -> base64 public key
        self.locked_days: set[tuple[str, str]] = set()   # (employee_id or '*', local_date) frozen by payroll
        self.commands: list[MemoryCommand] = []
        self.consents: dict[str, str] = {}      # f'{employee_id}:{modality}' -> consent id
        self.source_refusals: list[tuple[str, str]] = []   # (serial, address) alerts raised
        self.audit_events: list[tuple[str, str, dict]] = []   # (action, table, after) queued for the audit log
        self._next_cmd = 1

    def add_device(self, serial_no: str, **kw) -> DeviceRecord:
        rec = DeviceRecord(id=kw.pop('id', None) or str(uuid.uuid4()), serial_no=serial_no, **kw)
        self.devices[serial_no] = rec
        return rec

    def get_device(self, serial_no: str) -> DeviceRecord | None:
        return self.devices.get(serial_no)

    def touch(self, serial_no: str, **patch) -> None:
        d = self.devices.get(serial_no)
        if d:
            for k, v in patch.items():
                if v is not None:
                    setattr(d, k, v)

    def learn_source(self, device: DeviceRecord, ip: str) -> str | None:
        d = self.devices.get(device.serial_no)
        if d and not d.source_cidr:
            d.source_cidr, d.source_confirmed = host_cidr(ip), False
        return d.source_cidr if d else None

    def record_source_refusal(self, device: DeviceRecord, ip: str) -> bool:
        # One alert per device for the store's lifetime (tests, --memory); the PostgreSQL store repeats it hourly.
        if any(sn == device.serial_no for sn, _ in self.source_refusals):
            return False
        self.source_refusals.append((device.serial_no, ip))
        return True

    def audit_archive(self, action: str, after: dict) -> None:
        self.audit_events.append((action, 'raw_archive', after))

    def resolve_employee(self, device_id: str, pin: str, local_date: str | None = None) -> str | None:
        return self.mappings.get(f'{device_id}:{pin}')

    def resolve_for_punch(self, device: DeviceRecord, pin: str, local_date: str) -> tuple[str | None, bool]:
        emp = self.resolve_employee(device.id, pin, local_date)
        return emp, (emp or '*', local_date) in self.locked_days or ('*', local_date) in self.locked_days

    def _duplicate(self, p: NormalizedPunch) -> str | None:
        rows = [q for q in self.punches] + [q.punch for q in self.quarantine]
        if any(q.idempotency_key == p.idempotency_key for q in rows):
            return 'duplicate'
        if any(q.device_id == p.device_id and q.device_user_pin == p.device_user_pin and _near(q.punched_at_ms, p.punched_at_ms)
               for q in rows):
            return 'near_duplicate'
        return None

    def record_signing_key(self, key_id: str, public_key: str) -> None:
        self.signing_keys.setdefault(key_id, public_key)

    def insert_punch(self, p: NormalizedPunch) -> str:
        dup = self._duplicate(p)
        if dup:
            return dup
        self.punches.append(p)
        return 'inserted'

    def quarantine_punch(self, p: NormalizedPunch, company_id: str | None, reason: str, detail: dict) -> str:
        dup = self._duplicate(p)
        if dup:
            return dup
        self.quarantine.append(QuarantinedPunch(p, company_id, reason, dict(detail)))
        return 'quarantined'

    def enqueue_recompute(self, employee_id: str, local_date: str, reason: str) -> None:
        if not any(q['employeeId'] == employee_id and q['localDate'] == local_date for q in self.recompute_queue):
            self.recompute_queue.append({'employeeId': employee_id, 'localDate': local_date, 'reason': reason})

    def insert_template(self, t: TemplateRecord) -> None:
        self.templates.append(t)

    def grant_consent(self, employee_id: str, modality: str) -> str:
        cid = str(uuid.uuid4())
        self.consents[f'{employee_id}:{modality}'] = cid
        return cid

    def revoke_consent(self, employee_id: str, modality: str) -> None:
        self.consents.pop(f'{employee_id}:{modality}', None)

    def active_consent_id(self, employee_id: str, modality: str) -> str | None:
        return self.consents.get(f'{employee_id}:{modality}')

    def enqueue_command(self, device_id: str, command: str) -> int:
        assert_allowed_command(command, self.allow_dangerous_commands)
        cid = self._next_cmd
        self._next_cmd += 1
        self.commands.append(MemoryCommand(id=cid, device_id=device_id, command=command))
        return cid

    def pop_queued_commands(self, device_id: str, now: datetime | None = None) -> list[dict]:
        """Hand out the device's queued commands, each with a fresh delivery nonce as its id."""
        now_ms = ms_from_dt(now or _now_dt())
        for c in self.commands:
            if (c.device_id == device_id and c.status == 'sent' and c.sent_at_ms is not None
                    and now_ms - c.sent_at_ms > COMMAND_ACK_TIMEOUT_MS):
                c.status = 'queued' if c.attempts < COMMAND_MAX_ATTEMPTS else 'failed'
        out = []
        for c in [c for c in self.commands if c.device_id == device_id and c.status == 'queued']:
            if not is_allowed_command(c.command, self.allow_dangerous_commands):
                c.status = 'failed'
                log.warning('command %s refused at delivery: not on the allow-list', c.id)
                continue
            c.status, c.sent_at_ms, c.attempts, c.nonce = 'sent', now_ms, c.attempts + 1, new_nonce()
            out.append({'id': c.nonce, 'command': c.command})
        return out

    def ack_command(self, device_id: str, nonce: int, return_code: int) -> bool:
        c = next((x for x in self.commands if x.device_id == device_id and x.status == 'sent' and x.nonce == nonce), None)
        if c:
            c.status = 'acked' if return_code >= 0 else 'failed'
            c.return_code = return_code
        return c is not None

    def list_devices(self, status: str | None = None, protocol: str | None = None,
                     company_id: str | None = None) -> list[DeviceRecord]:
        return [d for d in self.devices.values() if (not status or d.status == status)
                and (not protocol or d.protocol == protocol) and (not company_id or d.company_id == company_id)]

    def count_punches(self, device_id: str, local_date: str) -> int:
        return sum(1 for p in self.punches if p.device_id == device_id and p.local_date == local_date)


_COLS = ('id', 'company_id', 'serial_no', 'vendor', 'protocol', 'status', 'tz_offset_min', 'attlog_stamp', 'oplog_stamp',
         'comm_key_hash', 'source_cidr', 'source_confirmed_at', 'pending_expires_at', 'last_source_ip')


def _rec(r: dict) -> DeviceRecord:
    return DeviceRecord(id=str(r['id']), serial_no=r['serial_no'], vendor=r['vendor'], protocol=r['protocol'],
                        status=r['status'], tz_offset_min=r['tz_offset_min'], attlog_stamp=r['attlog_stamp'],
                        oplog_stamp=r['oplog_stamp'], comm_key_hash=r['comm_key_hash'],
                        company_id=str(r['company_id']) if r['company_id'] else None,
                        source_cidr=r['source_cidr'], source_confirmed=r['source_confirmed_at'] is not None,
                        pending_expires_ms=ms_from_dt(r['pending_expires_at']) if r['pending_expires_at'] else None,
                        last_source_ip=r['last_source_ip'])


def _is_unique_violation(e: IntegrityError) -> bool:
    return isinstance(e.__cause__, psycopg_errors.UniqueViolation)


def lock_device_pin(device_id: str, pin: str, using: str = 'default') -> None:
    """Serialise the duplicate check and insert of one device PIN's punches until the transaction ends (two
    concurrent pushes of the same instant with different verify modes must not both be stored)."""
    with connections[using].cursor() as cur:
        # Raw SQL: a transaction-scoped advisory lock (no ORM API).
        cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', [f'punch:{device_id}:{pin}'])


def duplicate_state(device_id: str, pin: str, idempotency_key: str, at: datetime, using: str = 'default') -> str | None:
    """'duplicate' when this very record is already stored (in punch_event or in quarantine), 'near_duplicate' when
    the same device and PIN punched within NEAR_DUPLICATE_WINDOW_MS whatever the verify mode, else None. One query."""
    window = timedelta(milliseconds=NEAR_DUPLICATE_WINDOW_MS)
    near_p = PunchEvent.objects.db_manager(using).filter(device_id=device_id, device_user_pin=pin,
                                                         punched_at__range=(at - window, at + window))
    near_q = PunchQuarantine.objects.db_manager(using).filter(device_id=device_id, device_user_pin=pin,
                                                              punched_at__range=(at - window, at + window))
    row = (Device.objects.db_manager(using).filter(pk=device_id)
           .annotate(same_p=Exists(near_p.filter(idempotency_key=idempotency_key, punched_at=at)),
                     same_q=Exists(near_q.filter(idempotency_key=idempotency_key)),
                     any_p=Exists(near_p), any_q=Exists(near_q))
           .values_list('same_p', 'same_q', 'any_p', 'any_q').first())
    if not row:
        return None
    if row[0] or row[1]:
        return 'duplicate'
    if row[2] or row[3]:
        return 'near_duplicate'
    return None


def _day_locked(employee_ref, local_date: date):
    """Exists: the employee's latest version of the day is locked (attendance.service.is_attendance_locked)."""
    newer = AttendanceDay.objects.filter(employee=OuterRef('employee'), local_date=OuterRef('local_date'),
                                         version__gt=OuterRef('version'))
    return Exists(AttendanceDay.objects.exclude(Exists(newer))
                  .filter(employee_id=employee_ref, local_date=local_date, locked_at__isnull=False))


def _period_locked(company_ref, local_date: date):
    """Exists: payroll has locked the attendance of the company's period that holds the date."""
    return Exists(PayrollPeriod.objects.filter(company_id=company_ref, attendance_locked_at__isnull=False,
                                               start_ad__lte=local_date, end_ad__gte=local_date))


class PostgresStore:
    """Shares the schema owned by the API, through the Django ORM (one connection per server thread).

    Devices belong to a company (device.company_id, set when HR approves the terminal). A punch or template is mapped
    only to an employee of the device's own company: a PIN mapping that points at another company's employee is
    ignored, so a terminal of one company of a group can never record attendance for a sister company."""

    def __init__(self, allow_dangerous_commands: bool = False, using: str = 'default'):
        self.allow_dangerous_commands = allow_dangerous_commands
        self.using = using

    def _qs(self, model):
        return model.objects.db_manager(self.using).all()

    def get_device(self, serial_no: str) -> DeviceRecord | None:
        r = self._qs(Device).filter(serial_no=serial_no).values(*_COLS).first()
        return _rec(r) if r else None

    def touch(self, serial_no: str, *, last_seen_at=None, last_handshake_at=None, push_version=None, fw_version=None,
              attlog_stamp=None, oplog_stamp=None, clock_drift_sec=None, last_source_ip=None) -> None:
        patch = {k: v for k, v in dict(
            last_seen_at=last_seen_at, last_handshake_at=last_handshake_at, push_version=push_version,
            fw_version=fw_version, attlog_stamp=attlog_stamp, oplog_stamp=oplog_stamp,
            clock_drift_sec=clock_drift_sec, last_source_ip=last_source_ip).items() if v is not None}
        if patch:
            self._qs(Device).filter(serial_no=serial_no).update(**patch)

    def _audit(self, action: str, device: DeviceRecord, after: dict) -> None:
        # The gateway acts for no person. Queued for the worker, which appends it to the audit log (the audit MAC needs
        # the data keyring, which the gateway does not hold), in this same transaction. A plain
        # INSERT: the ORM's create() reads the new row back (RETURNING id, occurred_at), and the gateway's database role
        # may only add to this queue, never read it.
        from psycopg.types.json import Jsonb
        with connections[self.using].cursor() as cur:
            cur.execute('INSERT INTO gateway_audit_event (action, table_name, row_id, after) VALUES (%s, %s, %s, %s)',
                        [action, 'device', str(device.id), Jsonb(after)])

    def audit_archive(self, action: str, after: dict) -> None:
        """The raw archive's own deletions (GATEWAY_RAW_RETENTION_DAYS) and manage.py raw_archive, queued for the audit
        log like _audit (a summary: folders, file counts, bytes, dates; never a body)."""
        from psycopg.types.json import Jsonb
        with connections[self.using].cursor() as cur:
            cur.execute('INSERT INTO gateway_audit_event (action, table_name, row_id, after) VALUES (%s, %s, NULL, %s)',
                        [action, 'raw_archive', Jsonb(after)])

    def learn_source(self, device: DeviceRecord, ip: str) -> str | None:
        """Trust on first use for a device with no binding (a terminal registered or approved before binding existed):
        its first authenticated contact records the address, which an administrator then confirms or edits on the
        Devices page. Conditional, so two first contacts at once cannot both win. Returns the binding now in force."""
        cidr = host_cidr(ip)
        with transaction.atomic(using=self.using):
            won = self._qs(Device).filter(pk=device.id, source_cidr__isnull=True).update(
                source_cidr=cidr, source_learned_at=Now(), source_confirmed_at=None, source_confirmed_by=None)
            if won:
                self._audit('learn_source', device, {'serialNo': device.serial_no, 'sourceCidr': cidr,
                                                     'confirmed': False})
        if won:
            log.warning('device %s: source address %s learned from its first contact; confirm it on the Devices page',
                        device.serial_no, cidr)
            return cidr
        return self._qs(Device).filter(pk=device.id).values_list('source_cidr', flat=True).first()

    def record_source_refusal(self, device: DeviceRecord, ip: str) -> bool:
        """The first refusal for a device in an hour is recorded on it (address and time, shown on the Devices page) and
        audited; the worker reports it to the company's HR (hajiri.devices.jobs), so the gateway's database role reads no
        user data. Later ones in that hour, from any address, write nothing (the gateway logs each). Returns
        whether this one raised the alert."""
        cutoff = _now_dt() - REFUSAL_ALERT_INTERVAL
        with transaction.atomic(using=self.using):
            alert = self._qs(Device).filter(pk=device.id).filter(
                Q(source_refused_at__isnull=True) | Q(source_refused_at__lt=cutoff)
            ).update(source_refused_ip=ip, source_refused_at=Now())
            if not alert:
                return False     # already alerted for this device within the hour: no write at all
            self._audit('source_refused', device, {'serialNo': device.serial_no, 'sourceIp': ip,
                                                   'sourceCidr': device.source_cidr})
        return True

    def resolve_employee(self, device_id: str, pin: str, local_date: str) -> str | None:
        # Scoped to the device's company: the mapped employee must belong to the company that owns the terminal.
        d = date.fromisoformat(local_date)
        emp = (self._qs(DeviceUserMap)
               .filter(device_id=device_id, device_user_pin=pin, valid__contains=d,
                       employee__company_id=F('device__company_id'))
               .values_list('employee_id', flat=True).first())
        if not emp:
            emp = self._branch_pins(device_id, pin, d).values_list('employee_id', flat=True).first()
        return str(emp) if emp else None

    def _branch_pins(self, device_id: str, pin: str, d: date):
        """The branch-wide mapping of a terminal user number (branch_device_user): the
        fallback when the terminal has no mapping of its own for the PIN. The terminal's branch, an employee of the
        terminal's company."""
        device = self._qs(Device).filter(pk=device_id)
        return self._qs(BranchDeviceUser).filter(branch_id=Subquery(device.values('branch_id')[:1]), device_user_pin=pin,
                                                 valid__contains=d, employee__company_id=Subquery(device.values('company_id')[:1]))

    def resolve_for_punch(self, device: DeviceRecord, pin: str, local_date: str) -> tuple[str | None, bool]:
        """The employee a punch belongs to and whether payroll has locked that day for them: one query for a mapped PIN
        (the lock is the attendance service's is_attendance_locked), one more for an unmapped PIN (its company's
        period lock)."""
        d = date.fromisoformat(local_date)
        row = (self._qs(DeviceUserMap)
               .filter(device_id=device.id, device_user_pin=pin, valid__contains=d, employee__company_id=F('device__company_id'))
               .annotate(day_locked=_day_locked(OuterRef('employee_id'), d),
                         period_locked=_period_locked(OuterRef('device__company_id'), d))
               .values_list('employee_id', 'day_locked', 'period_locked').first())
        if row:
            return str(row[0]), bool(row[1] or row[2])
        if not device.company_id:
            return None, False
        locked = self._qs(PayrollPeriod).filter(company_id=device.company_id, attendance_locked_at__isnull=False,
                                                start_ad__lte=d, end_ad__gte=d).exists()
        branch = (self._branch_pins(device.id, pin, d).annotate(day_locked=_day_locked(OuterRef('employee_id'), d))
                  .values_list('employee_id', 'day_locked').first())
        if branch:
            return str(branch[0]), bool(branch[1] or locked)
        return None, locked

    def record_signing_key(self, key_id: str, public_key: str) -> None:
        """Record the public key punches will name (once; punch_signing_key is append-only)."""
        with connections[self.using].cursor() as cur:
            cur.execute('INSERT INTO punch_signing_key (key_id, public_key) VALUES (%s, %s) ON CONFLICT (key_id) DO NOTHING',
                        [key_id, public_key])

    def insert_punch(self, p: NormalizedPunch) -> str:
        at = dt_from_ms(p.punched_at_ms)
        try:
            with transaction.atomic(using=self.using):
                lock_device_pin(p.device_id, p.device_user_pin, self.using)
                dup = duplicate_state(p.device_id, p.device_user_pin, p.idempotency_key, at, self.using)
                if dup:
                    return dup
                self._qs(PunchEvent).create(
                    device_id=p.device_id, device_sn=p.device_sn, vendor=p.vendor, device_user_pin=p.device_user_pin,
                    employee_id=p.employee_id, punched_at=at, device_local_time=p.device_local_time,
                    local_date=date.fromisoformat(p.local_date), direction=p.direction, verify_mode=p.verify_mode,
                    source=p.source, raw=p.raw, gateway_signature=p.gateway_signature,
                    signing_key_id=p.signing_key_id or None, idempotency_key=p.idempotency_key)
        except IntegrityError as e:
            # The (idempotency_key, punched_at) unique index: the same record was already stored.
            if not _is_unique_violation(e):
                raise
            return 'duplicate'
        return 'inserted'

    def quarantine_punch(self, p: NormalizedPunch, company_id: str | None, reason: str, detail: dict) -> str:
        """Hold a punch back for HR: it is not in punch_event, so no attendance reader ever counts it."""
        at = dt_from_ms(p.punched_at_ms)
        try:
            with transaction.atomic(using=self.using):
                lock_device_pin(p.device_id, p.device_user_pin, self.using)
                dup = duplicate_state(p.device_id, p.device_user_pin, p.idempotency_key, at, self.using)
                if dup:
                    return dup
                self._qs(PunchQuarantine).create(
                    company_id=company_id, device_id=p.device_id, device_sn=p.device_sn, vendor=p.vendor,
                    device_user_pin=p.device_user_pin, employee_id=p.employee_id, punched_at=at,
                    device_local_time=p.device_local_time, local_date=date.fromisoformat(p.local_date),
                    direction=p.direction, verify_mode=p.verify_mode, source=p.source, raw=p.raw,
                    gateway_signature=p.gateway_signature, signing_key_id=p.signing_key_id or None,
                    idempotency_key=p.idempotency_key, reason=reason, detail=detail)
        except IntegrityError as e:
            # punch_quarantine_instant_key: the same instant is already held.
            if not _is_unique_violation(e):
                raise
            return 'duplicate'
        return 'quarantined'

    def enqueue_recompute(self, employee_id: str, local_date: str, reason: str) -> None:
        self._qs(RecomputeQueue).bulk_create(
            [RecomputeQueue(employee_id=employee_id, local_date=date.fromisoformat(local_date), reason=reason,
                            enqueued_at=Now())],
            update_conflicts=True, unique_fields=['employee', 'local_date'], update_fields=['enqueued_at', 'reason'])

    def insert_template(self, t: TemplateRecord) -> None:
        self._qs(BiometricTemplate).create(
            employee_id=t.employee_id, device_user_pin=t.device_user_pin, modality=t.modality,
            vendor_format=t.vendor_format, ciphertext=t.ciphertext, key_version=t.key_version, aad_hash=t.aad_hash,
            enrolled_on_device_id=t.device_id, consent_id=t.consent_id)

    def active_consent_id(self, employee_id: str, modality: str) -> str | None:
        cid = (self._qs(ConsentRecord).filter(employee_id=employee_id, modality=modality, revoked_at__isnull=True)
               .order_by('-granted_at').values_list('id', flat=True).first())
        return str(cid) if cid else None

    def enqueue_command(self, device_id: str, command: str) -> int:
        assert_allowed_command(command, self.allow_dangerous_commands)
        return int(self._qs(DeviceCommand).create(device_id=device_id, command=command).id)

    def pop_queued_commands(self, device_id: str, now: datetime | None = None) -> list[dict]:
        """Hand out the device's queued commands. Each delivery carries a fresh random nonce as its command id, and only
        an acknowledgement echoing that nonce completes the command. A command that is not on the allow-list
        is never delivered (whatever queued it) and is marked failed."""
        now = now or _now_dt()
        S = DeviceCommand.Status
        commands = self._qs(DeviceCommand).filter(device_id=device_id)
        with transaction.atomic(using=self.using):
            # Resend policy: sent-but-unacknowledged commands older than the ack timeout go back to the queue once, then fail.
            commands.filter(status=S.SENT, sent_at__lt=now - timedelta(milliseconds=COMMAND_ACK_TIMEOUT_MS)).update(
                status=Case(When(attempts__lt=COMMAND_MAX_ATTEMPTS, then=Value(S.QUEUED)), default=Value(S.FAILED),
                            output_field=TextField()))
            # Two pollers of the same terminal never get the same command twice.
            queued = list(commands.filter(status=S.QUEUED).order_by('id').select_for_update(skip_locked=True)
                          .values_list('id', 'command'))
            refused = [i for i, c in queued if not is_allowed_command(c, self.allow_dangerous_commands)]
            if refused:
                commands.filter(id__in=refused).update(status=S.FAILED)
                log.warning('commands %s refused at delivery: not on the allow-list', refused)
            nonces = {i: new_nonce() for i, _ in queued if i not in refused}
            if nonces:
                commands.filter(id__in=list(nonces)).update(
                    status=S.SENT, sent_at=now, attempts=F('attempts') + 1,
                    delivery_nonce=Case(*[When(id=i, then=Value(n)) for i, n in nonces.items()], output_field=BigIntegerField()))
            out = [{'id': nonces[i], 'command': c} for i, c in queued if i in nonces]
        return out

    def ack_command(self, device_id: str, nonce: int, return_code: int) -> bool:
        """Complete the sent command whose latest delivery carried this nonce. Commands sent before the upgrade (no
        nonce) are still matched by their id until they are re-delivered."""
        S = DeviceCommand.Status
        done = self._qs(DeviceCommand).filter(
            Q(delivery_nonce=nonce) | Q(delivery_nonce__isnull=True, id=nonce), device_id=device_id, status=S.SENT,
        ).update(status=S.ACKED if return_code >= 0 else S.FAILED, return_code=return_code, acked_at=Now())
        return bool(done)

    def list_devices(self, status: str | None = None, protocol: str | None = None,
                     company_id: str | None = None) -> list[DeviceRecord]:
        """Every device of the deployment, or with `company_id` only that company's (Device.objects.for_company)."""
        qs = self._qs(Device).for_company(company_id) if company_id else self._qs(Device)
        if status:
            qs = qs.filter(status=status)
        if protocol:
            qs = qs.filter(protocol=protocol)
        return [_rec(r) for r in qs.order_by('serial_no').values(*_COLS)]

    def count_punches(self, device_id: str, local_date: str) -> int:
        return self._qs(PunchEvent).filter(device_id=device_id, local_date=date.fromisoformat(local_date)).count()
