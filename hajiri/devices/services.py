"""
Biometric terminals: registration, activation, source binding, keys, PIN mappings, unmapped punches, the command queue
and the review of punches the gateway held back.
HR and admin only (punch review: the attendance area);
every query is scoped to the user's active company.

Terminals never register themselves. HR adds a terminal by serial number; the gateway accepts its contacts
while that registration is open and binds it to the address it comes from; HR activates it, confirming that address.
Terminals the old gateway registered by itself belong to no company: only an install-level administrator
sees and claims them.
"""
from __future__ import annotations

import hashlib
import ipaddress
import re
import secrets
from datetime import date, timedelta

from django.db import connection, transaction
from django.db.backends.postgresql.psycopg_any import DateRange
from django.contrib.postgres.fields import DateRangeField
from django.db.models import (BooleanField, Count, Exists, ExpressionWrapper, F, Func, IntegerField, OuterRef, Q,
                              QuerySet, Subquery, TextField, Value)
from django.db.models.functions import Cast, Coalesce, Now

from hajiri.attendance.service import enqueue_recompute, is_attendance_locked, recompute_day, recompute_queued_for
from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, company_id_of, has_module, has_role
from hajiri.core.clock import now, npt_today
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, HttpError, NotFoundError
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.db.models import (Branch, Company, Device, DeviceCommand, DeviceCommandRequest, DeviceUserMap, Employee,
                              PayrollPeriod, PunchEvent, PunchQuarantine)
from hajiri.gateway.app import affected_dates, serial_of
from hajiri.gateway.store import NEAR_DUPLICATE_WINDOW_MS, lock_device_pin, normalise_cidr

from .constants import (APPROVAL_COMMANDS, COMMAND_REQUEST, COMMANDS, MIN_PREFIX, OFFLINE_AFTER_SECONDS,  # noqa: F401
                        PAGE_COMMANDS, PIN_MESSAGE, PIN_RE, PROTOCOL, PSEUDO_VENDORS, QUARANTINE_MODULE, REASON_MAX,
                        REASON_MIN, ROLES, SERIAL_MESSAGE, VENDOR, VENDOR_PROTOCOL)
from .serializers import (ActivateIn, CommandIn, DeviceIn, MapIn, QuarantineBulkIn, QuarantineDecisionIn,
                          QuarantineQuery, SourceIn)

DEVICE_FIELDS = ('id', 'company_id', 'branch_id', 'serial_no', 'vendor', 'protocol', 'name', 'status', 'fw_version',
                 'push_version', 'tz_offset_min', 'last_handshake_at', 'last_seen_at', 'created_at',
                 # source binding and registration
                 'source_cidr', 'source_learned_at', 'source_confirmed_at', 'last_source_ip', 'source_refused_ip',
                 'source_refused_at', 'pending_expires_at')


def _require(user: AuthUser) -> str:
    if not has_role(user, *ROLES):
        raise ForbiddenError(f'requires role {" or ".join(ROLES)}')
    return company_id_of(user)


def is_install_admin(user: AuthUser) -> bool:
    """Who may see and claim terminals that belong to no company (those the old gateway registered by
    itself): an administrator of a single-company install, or a group administrator of a group that holds every
    company of the install. One query."""
    if not user.company_id or not has_role(user, 'admin'):
        return False
    others = Company.objects.exclude(pk=user.company_id)
    if user.group_id and 'group_admin' in user.group_roles:
        others = others.exclude(group_id=user.group_id)
    return not others.exists()


def _id(v) -> str:
    return parse_uuid(str(v))


def device_name(name: str) -> str:
    """Terminal user names travel in a tab-separated, newline-delimited command: strip every control character."""
    s = re.sub(r'[\x00-\x1f\x7f]', ' ', name or '')
    return re.sub(r'\s+', ' ', s).strip()[:24]


def userinfo_command(pin: str, name: str) -> str:
    return f'DATA UPDATE USERINFO PIN={pin}\tName={device_name(name)}\tPri=0'


def live_status(d: dict) -> str:
    """Active devices are shown as online/offline; pending and disabled keep their lifecycle status."""
    if d.get('status') != Device.Status.ACTIVE:
        return d.get('status') or ''
    return 'offline' if d.get('offline') else 'online'


# ---------------------------------------------------------------- querysets

def count_of(qs: QuerySet, group: str) -> Coalesce:
    """A correlated `(SELECT count(*) ...)` for an annotation; `group` is the column the subquery is tied to."""
    sub = qs.order_by().values(group).annotate(n=Count('*')).values('n')
    return Coalesce(Subquery(sub, output_field=IntegerField()), 0)


def offline_q() -> Q:
    return Q(last_seen_at__isnull=True) | Q(last_seen_at__lt=Now() - timedelta(seconds=OFFLINE_AFTER_SECONDS))


def terminals(cid: str, user: AuthUser | None = None) -> QuerySet:
    """Devices of the company; terminals that belong to no company only for an install-level administrator (a
    company's HR cannot see, or claim, a terminal nobody registered)."""
    q = Q(company_id=cid)
    if user is not None and is_install_admin(user):
        q |= Q(company__isnull=True)
    return Device.objects.filter(q)


def superseded() -> Exists:
    """punch_event is append-only: a punch that a later row supersedes is no longer current."""
    return Exists(PunchEvent.objects.filter(supersedes_id=OuterRef('id')))


def unmapped_punch_queryset(cid: str) -> QuerySet:
    """Current punches from the company's devices whose PIN is not mapped to an employee."""
    return PunchEvent.objects.filter(employee__isnull=True, device__company_id=cid).exclude(superseded())


# ---------------------------------------------------------------- reads

def _devices(cid: str, user: AuthUser | None = None) -> QuerySet:
    today = npt_today()
    mapped = DeviceUserMap.objects.filter(device=OuterRef('pk'), valid__contains=today)
    queued = DeviceCommand.objects.filter(device=OuterRef('pk'), status=DeviceCommand.Status.QUEUED)
    return (terminals(cid, user)
            .annotate(offline=ExpressionWrapper(offline_q(), output_field=BooleanField()),
                      mapped_users=count_of(mapped, 'device'), queued_commands=count_of(queued, 'device'),
                      has_key=ExpressionWrapper(Q(comm_key_hash__isnull=False), output_field=BooleanField()),
                      source_confirmed=ExpressionWrapper(Q(source_confirmed_at__isnull=False), output_field=BooleanField()))
            .values(*DEVICE_FIELDS, 'offline', 'mapped_users', 'queued_commands', 'has_key', 'source_confirmed')
            .order_by('status', '-created_at'))


def _with_registration(d: dict, at=None) -> dict:
    """registration_open: a pending terminal whose registration still accepts its contacts."""
    at = at or now()
    d['registration_open'] = bool(d['status'] == Device.Status.PENDING and d['pending_expires_at']
                                  and d['pending_expires_at'] > at)
    return d


def list_devices(user: AuthUser) -> list[dict]:
    at = now()
    return [_with_registration(d, at) for d in _devices(_require(user), user)]


def get_device(user: AuthUser, device_id) -> dict:
    """One device as list_devices shows it (terminals of no company only for an install admin), or 404."""
    cid = _require(user)
    d = _devices(cid, user).filter(pk=_id(device_id)).first()
    if d is None:
        raise NotFoundError('device not found')
    return _with_registration(d)


def mappings(user: AuthUser, device_id) -> list[dict]:
    cid = _require(user)
    qs = (DeviceUserMap.objects.filter(device_id=_id(device_id), device__company_id=cid)
          .order_by('device_user_pin', 'valid__startswith')
          .values('device_user_pin', 'employee_id', emp_code=F('employee__emp_code'), name_en=F('employee__name_en'),
                  valid_text=Cast('valid', TextField())))
    return [{'device_user_pin': m['device_user_pin'], 'employee_id': m['employee_id'], 'emp_code': m['emp_code'],
             'name_en': m['name_en'], 'valid': m['valid_text']} for m in qs]


def commands(user: AuthUser, device_id) -> list[dict]:
    cid = _require(user)
    return list(DeviceCommand.objects.filter(device_id=_id(device_id), device__company_id=cid).order_by('-id')
                .values('id', 'command', 'status', 'return_code', 'queued_at', 'sent_at', 'acked_at')[:100])


def command_requests(user: AuthUser, device_id) -> list[dict]:
    """Commands of this terminal that wait for, or got, a second person's decision (CLEAR LOG), newest first. Another
    company's terminal is not found."""
    cid = _require(user)
    did = _id(device_id)
    if not terminals(cid, user).filter(pk=did).exists():
        raise NotFoundError('device not found')
    return [{**r, 'id': str(r['id']), 'command_id': None if r['command_id'] is None else str(r['command_id'])}
            for r in DeviceCommandRequest.objects.for_company(cid).filter(device_id=did)
            .order_by('-created_at')
            .values('id', 'command', 'reason', 'status', 'created_at', 'decided_at', 'decision_reason',
                    requested_by_name=F('requested_by__name'), decided_by_name=F('decided_by__name'),
                    command_id=F('queued_command_id'))[:20]]


def unmapped_punches(user: AuthUser) -> list[dict]:
    """Punches from active devices whose PIN is not mapped to an employee (HR queue)."""
    cid = _require(user)
    same_pin = PunchEvent.objects.filter(device_id=OuterRef('device_id'), device_user_pin=OuterRef('device_user_pin'),
                                         employee__isnull=True)
    return list(unmapped_punch_queryset(cid)
                .annotate(total_for_pin=count_of(same_pin, 'device_id'))
                .order_by('-ingested_at')
                .values('id', 'device_id', 'device_sn', 'device_user_pin', 'punched_at', 'local_date', 'verify_mode',
                        'total_for_pin')[:500])


def branches(user: AuthUser) -> list[dict]:
    cid = _require(user)
    return list(Branch.objects.for_company(cid).order_by('code').values('id', 'code', 'name_en'))


# ---------------------------------------------------------------- registration and lifecycle

def binding(value) -> str | None:
    """A source binding as stored ('10.0.0.5/32', '10.0.0.0/24'), or None for none. BadRequestError when it is not an
    address or network, or is so wide that it would not identify a terminal (wider than /16, or /48 for IPv6)."""
    if value is None or not str(value).strip():
        return None
    try:
        cidr = normalise_cidr(value)
    except ValueError:
        raise BadRequestError('the address must be an IP address or network, such as 192.168.1.20 or 192.168.1.0/24') from None
    net = ipaddress.ip_network(cidr)
    if net.prefixlen < MIN_PREFIX[net.version]:
        raise BadRequestError(f'the network {cidr} is too wide to identify a terminal; use /{MIN_PREFIX[net.version]} '
                              'or narrower')
    return cidr


def _key() -> tuple[str, str]:
    key = secrets.token_urlsafe(24)
    return key, hashlib.sha256(key.encode()).hexdigest()


def register_device(user: AuthUser, body: dict) -> dict:
    """
    Add a terminal by its serial number before it contacts the gateway. The registration is open for
    `expiresInHours` (default 72): only then does the gateway accept the terminal's first contact, binding it to the
    address it comes from unless `sourceCidr` sets the address now. HR then activates it. A Hikvision terminal gets its
    device key now (shown once; it goes into the terminal's listening-host settings). Adding a serial that is already
    pending for this company renews its registration; a serial registered anywhere else is a 409 that does not say
    where, except for an install-level administrator, who may claim a terminal that is not active and belongs to no
    company (self-registered with the old gateway) or is still pending for another company (a stale or wrong
    registration).
    """
    cid = _require(user)
    b = validate(DeviceIn, body)
    sn = b['serialNo']
    if serial_of(sn) != sn:
        raise BadRequestError(SERIAL_MESSAGE)
    if b.get('branchId') and not Branch.objects.for_company(cid).filter(pk=b['branchId']).exists():
        raise NotFoundError('branch not found')
    cidr = binding(b.get('sourceCidr'))
    vendor = b['vendor']
    protocol = VENDOR_PROTOCOL[vendor]
    at = now()
    expires = at + timedelta(hours=b['expiresInHours'])
    key, dropped = None, 0
    with transaction.atomic():
        d = Device.objects.select_for_update().filter(serial_no=sn).first()
        if d is not None:
            mine = str(d.company_id) == cid and d.status == Device.Status.PENDING
            claimable = (d.status == Device.Status.PENDING
                         or (d.company_id is None and d.status != Device.Status.ACTIVE))
            if not (mine or (claimable and is_install_admin(user))):
                raise ConflictError('a terminal with this serial number is already registered')
        before = None if d is None else {'companyId': d.company_id and str(d.company_id), 'status': d.status,
                                         'pendingExpiresAt': d.pending_expires_at and d.pending_expires_at.isoformat()}
        if d is None:
            d = Device.objects.create(serial_no=sn, vendor=vendor, protocol=protocol, status=Device.Status.PENDING,
                                      company_id=cid, name=b.get('name') or None, branch_id=b.get('branchId'),
                                      pending_expires_at=expires)
        else:
            if str(d.company_id) != cid:
                # A claim: nothing the previous company set up carries over, not the name, the branch, the address
                # binding, the device key (its administrators saw that key) nor commands it queued.
                d.name = d.branch_id = d.comm_key_hash = None
                d.source_cidr = d.source_learned_at = d.source_confirmed_at = d.source_confirmed_by_id = None
                d.source_refused_ip = d.source_refused_at = None
                dropped = (DeviceCommand.objects.filter(device_id=d.id, status__in=(DeviceCommand.Status.QUEUED,
                                                                                    DeviceCommand.Status.SENT))
                           .update(status=DeviceCommand.Status.FAILED))
            d.company_id, d.vendor, d.protocol, d.status, d.pending_expires_at = cid, vendor, protocol, Device.Status.PENDING, expires
            if b.get('name'):
                d.name = b['name']
            if b.get('branchId'):
                d.branch_id = b['branchId']
        if cidr:
            d.source_cidr, d.source_learned_at, d.source_confirmed_at, d.source_confirmed_by_id = cidr, None, at, user.id
        if protocol == Device.Protocol.ADMS:
            d.comm_key_hash = None        # ADMS firmware cannot send a key: one would lock the terminal out
        elif not d.comm_key_hash:
            key, d.comm_key_hash = _key()
        d.save()
        after = {'serialNo': sn, 'vendor': vendor, 'protocol': protocol, 'companyId': cid,
                 'pendingExpiresAt': expires.isoformat(), 'sourceCidr': d.source_cidr, 'keyIssued': key is not None}
        if dropped:
            after['droppedCommands'] = dropped
        action = ('register' if before is None else 'renew_registration' if before['companyId'] == cid else 'claim')
        audit(action, 'device', actor_id=user.id, row_id=str(d.id), before=before, after=after)
    out = {'id': str(d.id), 'serial_no': sn, 'vendor': vendor, 'protocol': protocol, 'status': d.status,
           'pending_expires_at': expires, 'source_cidr': d.source_cidr}
    if key:
        out['key'] = key
    return out


def activate(user: AuthUser, device_id, body: dict) -> dict:
    """
    Approve a pending terminal for this company and confirm the address it is bound to (only active devices may push
    punches). A pending terminal must have contacted the gateway, so that its address is known, or be given
    `sourceCidr`. Also renames or moves an active terminal and re-activates a disabled one.
    """
    cid = _require(user)
    did = _id(device_id)
    b = validate(ActivateIn, body)
    if b.get('branchId') and not Branch.objects.for_company(cid).filter(pk=b['branchId']).exists():
        raise NotFoundError('branch not found')
    cidr = binding(b.get('sourceCidr'))
    at = now()
    with transaction.atomic():
        d = terminals(cid, user).select_for_update().filter(pk=did).first()
        if d is None:
            raise NotFoundError('device not found')
        was = d.status
        if was == Device.Status.PENDING and not (cidr or d.source_cidr):
            if d.pending_expires_at is None or d.pending_expires_at <= at:
                raise ConflictError('the registration expired before the terminal made contact; add the terminal again')
            raise ConflictError('the terminal has not contacted the gateway yet: activate it after its first contact, '
                                'when its address is known, or give its address')
        d.status, d.company_id, d.pending_expires_at = Device.Status.ACTIVE, cid, None
        if b.get('branchId'):
            d.branch_id = b['branchId']
        if b.get('name') is not None:
            d.name = b['name']
        fields = ['status', 'company', 'branch', 'name', 'pending_expires_at']
        if cidr:
            d.source_cidr, d.source_learned_at = cidr, None
        if cidr or (was == Device.Status.PENDING and d.source_confirmed_at is None):
            d.source_confirmed_at, d.source_confirmed_by_id = at, user.id      # activating confirms the binding
            fields += ['source_cidr', 'source_learned_at', 'source_confirmed_at', 'source_confirmed_by']
        d.save(update_fields=fields)
        r = {'id': str(d.id), 'serial_no': d.serial_no, 'status': d.status}
        audit('activate', 'device', actor_id=user.id, row_id=did,
              after={**r, 'sourceCidr': d.source_cidr, 'sourceConfirmed': d.source_confirmed_at is not None})
    return r


def set_source(user: AuthUser, device_id, body: dict) -> dict:
    """
    Set, confirm or clear the address a terminal must push from. A terminal that moved can be re-bound here;
    clearing the binding makes the gateway learn the address of the terminal's next contact again, which then waits
    for confirmation.
    """
    cid = _require(user)
    did = _id(device_id)
    b = validate(SourceIn, body)
    cidr = binding(b['cidr'])
    with transaction.atomic():
        d = (terminals(cid, user).exclude(vendor__in=PSEUDO_VENDORS).select_for_update().filter(pk=did).first())
        if d is None:
            raise NotFoundError('device not found')
        before = {'sourceCidr': d.source_cidr, 'confirmed': d.source_confirmed_at is not None}
        if cidr:
            d.source_cidr, d.source_learned_at, d.source_confirmed_at, d.source_confirmed_by_id = cidr, None, now(), user.id
        else:
            d.source_cidr = d.source_learned_at = d.source_confirmed_at = d.source_confirmed_by_id = None
        # The refusal alert has been dealt with: the next refusal, from any address, alerts again (the audit log keeps
        # the earlier one).
        d.source_refused_ip = d.source_refused_at = None
        d.save(update_fields=['source_cidr', 'source_learned_at', 'source_confirmed_at', 'source_confirmed_by',
                              'source_refused_ip', 'source_refused_at'])
        audit('set_source' if cidr else 'clear_source', 'device', actor_id=user.id, row_id=did, before=before,
              after={'sourceCidr': cidr, 'confirmed': cidr is not None})
    return {'id': str(d.id), 'serial_no': d.serial_no, 'source_cidr': cidr, 'source_confirmed': cidr is not None}


def issue_key(user: AuthUser, device_id) -> dict:
    """
    Issue (or rotate) the shared key for a device that can send one, such as a Hikvision terminal. Only the SHA-256
    is stored; the key is shown once and goes into the device's listening-host URL (?key=...). ZKTeco ADMS terminals
    cannot send a key.
    """
    cid = _require(user)
    did = _id(device_id)
    protocol = Device.objects.for_company(cid).filter(pk=did).values_list('protocol', flat=True).first()
    if protocol is None:
        raise NotFoundError('device not found')
    if protocol == Device.Protocol.ADMS:
        raise BadRequestError('ZKTeco ADMS terminals cannot send a device key; keep them on the office network')
    key = secrets.token_urlsafe(24)
    with transaction.atomic():
        Device.objects.filter(pk=did).update(comm_key_hash=hashlib.sha256(key.encode()).hexdigest())
        audit('rotate_key', 'device', actor_id=user.id, row_id=did)
    return {'key': key}


def disable(user: AuthUser, device_id) -> dict:
    cid = _require(user)
    did = _id(device_id)
    with transaction.atomic():
        d = (terminals(cid, user).exclude(vendor__in=PSEUDO_VENDORS).select_for_update()
             .filter(pk=did).first())
        if d is None:
            raise NotFoundError('device not found')
        d.status = Device.Status.DISABLED
        d.save(update_fields=['status'])
        audit('disable', 'device', actor_id=user.id, row_id=did)
    return {'id': str(d.id), 'serial_no': d.serial_no, 'status': d.status}


# ---------------------------------------------------------------- PIN mapping

def _day(d: str, n: int) -> str:
    return (date.fromisoformat(d) + timedelta(days=n)).isoformat()


def _reattributed_key(p: PunchEvent) -> str:
    """The superseding row's idempotency key: unique per original punch, the same for the same punch."""
    return hashlib.sha256(f'{p.idempotency_key}:reattributed:{p.id}'.encode()).hexdigest()


def map_pin(user: AuthUser, device_id, body: dict) -> dict:
    """
    Map a device PIN to an employee from `from` onwards. If the PIN is already mapped to someone else in that range
    the request is refused (409) unless `replace` is set, so a typo cannot silently take over a colleague's punches.
    Every punch for that PIN since `from` (unmapped or attributed to another employee) is re-attributed by inserting
    superseding rows (punch_event is append-only), and the affected days are recomputed for everyone involved.
    """
    cid = _require(user)
    did = _id(device_id)
    b = plain(validate(MapIn, body))
    dev = Device.objects.for_company(cid).filter(pk=did).values('serial_no', 'vendor').first()
    if not dev:
        raise NotFoundError('device not found')
    emp = Employee.objects.for_company(cid).filter(pk=b['employeeId']).values('emp_code', 'name_en').first()
    if not emp:
        raise NotFoundError('employee not found')
    pin, eid, start = b['pin'], b['employeeId'], date.fromisoformat(b['from'])
    pin_maps = DeviceUserMap.objects.filter(device_id=did, device_user_pin=pin)
    with transaction.atomic():
        with connection.cursor() as cur:
            # Raw SQL: a transaction-scoped advisory lock serialises two mappings of the same PIN (no ORM API).
            cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', [f'pinmap:{did}:{pin}'])
        holders = list(pin_maps.filter(valid__overlap=DateRange(start, None)).exclude(employee_id=eid)
                       .values('employee_id', emp_code=F('employee__emp_code'), name_en=F('employee__name_en'))
                       .order_by('employee_id').distinct())
        if holders and not b['replace']:
            who = ', '.join(f"{h['name_en']} ({h['emp_code']})" for h in holders)
            raise ConflictError(f"PIN {pin} on this device is already mapped to {who}. Confirm the replacement to move "
                                f"their punches since {b['from']} to {emp['name_en']}.")
        # Close any open mapping for this PIN, then open the new one.
        pin_maps.filter(valid__upper_inf=True, valid__startswith__lt=start).update(
            valid=Func(Func(F('valid'), function='lower'), Value(start), function='daterange',
                       output_field=DateRangeField()))
        pin_maps.filter(valid__startswith__gte=start).delete()
        DeviceUserMap.objects.create(device_id=did, device_user_pin=pin, employee_id=eid, valid=DateRange(start, None))
        # Current (not yet superseded) punches for this PIN since `from` that are not already this employee's.
        moving = list(PunchEvent.objects.filter(device_id=did, device_user_pin=pin, local_date__gte=start)
                      .exclude(employee_id=eid).exclude(superseded()).order_by('punched_at', 'id'))
        previous = list(dict.fromkeys((str(p.employee_id), p.local_date.isoformat()) for p in moving if p.employee_id))
        PunchEvent.objects.bulk_create([PunchEvent(
            device_id=p.device_id, device_sn=p.device_sn, vendor=p.vendor, device_user_pin=p.device_user_pin, employee_id=eid,
            punched_at=p.punched_at, device_local_time=p.device_local_time, local_date=p.local_date, direction=p.direction,
            verify_mode=p.verify_mode, source=p.source, raw=p.raw, gateway_signature=p.gateway_signature,
            signing_key_id=p.signing_key_id, idempotency_key=_reattributed_key(p), supersedes_id=p.id) for p in moving])
        dates = list(dict.fromkeys(p.local_date.isoformat() for p in moving))
        if b['syncToDevice'] and dev['vendor'] == Device.Vendor.ZKTECO:
            DeviceCommand.objects.create(device_id=did, command=userinfo_command(pin, emp['name_en']))
        audit('map_pin', 'device_user_map', actor_id=user.id, row_id=did,
              after={'pin': pin, 'employeeId': eid, 'from': b['from'], 'reattributed': len(moving),
                     'replaced': [str(h['employee_id']) for h in holders]})

    # Recompute both sides; a morning punch can belong to the previous day's shift.
    work: dict[tuple[str, str], None] = {}
    for d in dates:
        work[(eid, _day(d, -1))] = None
        work[(eid, d)] = None
    for e, d in previous:
        work[(e, _day(d, -1))] = None
        work[(e, d)] = None
    for e, d in work:
        recompute_day(e, d)
    moved_from = list(dict.fromkeys(e for e, _ in previous))
    return {'ok': True, 'reattributed': len(dates), 'dates': dates, 'movedFrom': moved_from}


# ---------------------------------------------------------------- commands

def queue_command(user: AuthUser, device_id, body: dict) -> dict:
    """
    Queue a command for the terminal (allow-listed verbs only; the database refuses anything else). A command that
    deletes data on the terminal (CLEAR LOG) is not queued: it becomes a request with a reason that a second person
    (HR or an administrator other than the requester) approves in the Approvals inbox, and the command is queued only
    then. Returns {'id'} for a queued command, {'requestId', 'status': 'pending'} for a request.
    """
    cid = _require(user)
    did = _id(device_id)
    b = validate(CommandIn, body)
    dev = Device.objects.for_company(cid).filter(pk=did).values('serial_no', 'name').first()
    if not dev:
        raise NotFoundError('device not found')
    if b['command'] in APPROVAL_COMMANDS:
        return _request_command(user, cid, did, dev, b['command'], (b.get('reason') or '').strip())
    with transaction.atomic():
        c = DeviceCommand.objects.create(device_id=did, command=b['command'])
        audit('device_command', 'device_command', actor_id=user.id, row_id=str(c.id), after={'command': b['command']})
    return {'id': int(c.id)}


def _request_command(user: AuthUser, cid: str, did: str, dev: dict, command: str, reason: str) -> dict:
    from hajiri.workflow.services import start_workflow
    if not REASON_MIN <= len(reason) <= REASON_MAX:
        raise BadRequestError(f'{command} deletes the punches stored on the terminal: give a reason of {REASON_MIN} to '
                              f'{REASON_MAX} characters; a second person approves it before it is sent')
    label = dev['name'] or dev['serial_no']
    with transaction.atomic():
        r = DeviceCommandRequest.objects.create(company_id=cid, device_id=did, command=command, reason=reason,
                                                requested_by_id=user.id)
        # The requester is the subject, so a requester with an employee record is not offered their own request.
        start_workflow(company_id=cid, object_type=COMMAND_REQUEST, object_id=str(r.id), employee_id=user.employee_id,
                       title='Terminal command needs a second approval',
                       body=f'{user.name} asks to run {command} on {label} ({dev["serial_no"]}): {reason}')
        audit('request', COMMAND_REQUEST, actor_id=user.id, row_id=str(r.id),
              after={'deviceId': did, 'serialNo': dev['serial_no'], 'command': command, 'reason': reason})
    return {'requestId': str(r.id), 'status': DeviceCommandRequest.Status.PENDING}


def command_request_decided(object_id: str, state: str, ctx) -> None:
    """
    The workflow's decision on a terminal command request, applied in the decision's transaction. Approval queues the
    command, but only from a second person who holds HR or admin in the company; anything else raises, which undoes
    the whole decision. The requester is told either way.
    """
    from hajiri.core.users import user_ids_with_role
    from hajiri.notifications.service import notify
    r = DeviceCommandRequest.objects.select_for_update().filter(pk=object_id).first()
    if r is None or r.status != DeviceCommandRequest.Status.PENDING:
        raise ConflictError('this command request was already decided')
    actor = str(ctx.actor_id)
    cid = str(r.company_id)
    dev = Device.objects.for_company(cid).filter(pk=r.device_id).values('status', 'serial_no', 'name').first()
    if state == 'approved':
        if actor == str(r.requested_by_id):
            raise ForbiddenError('a second person must approve this command: you asked for it')
        if actor not in user_ids_with_role(cid, 'hr'):
            raise ForbiddenError('only HR or an administrator may approve a terminal command')
        if dev is None or dev['status'] != Device.Status.ACTIVE:
            raise ConflictError('the terminal is not active, so the command cannot be sent')
        c = DeviceCommand.objects.create(device_id=r.device_id, command=r.command)
        r.status, r.queued_command_id = DeviceCommandRequest.Status.APPROVED, c.id
        audit('device_command', 'device_command', actor_id=actor, row_id=str(c.id),
              after={'command': r.command, 'requestId': str(r.id), 'requestedBy': str(r.requested_by_id),
                     'reason': r.reason})
    else:
        r.status = (DeviceCommandRequest.Status.CANCELLED if actor == str(r.requested_by_id)
                    else DeviceCommandRequest.Status.REJECTED)
    r.decided_by_id, r.decided_at, r.decision_reason = actor, now(), ctx.reason
    r.save(update_fields=['status', 'queued_command', 'decided_by', 'decided_at', 'decision_reason'])
    label = (dev and (dev['name'] or dev['serial_no'])) or 'the terminal'
    if actor != str(r.requested_by_id):
        notify(company_id=cid, user_id=str(r.requested_by_id), template=f'{COMMAND_REQUEST}.{r.status}',
               title=f'{r.command} {"approved" if r.status == "approved" else "not approved"}',
               body=(f'{r.command} on {label} was approved and queued.' if r.status == 'approved'
                     else f'{r.command} on {label} was not approved: {ctx.reason or "no reason given"}'),
               payload={'requestId': str(r.id), 'deviceId': str(r.device_id)})


def command_request_summary(inst: dict) -> dict:
    """The Approvals inbox card: which command, on which terminal, why and who asked."""
    r = (DeviceCommandRequest.objects.filter(pk=inst['object_id'])
         .values('command', 'reason', serial_no=F('device__serial_no'), device_name=F('device__name'),
                 requested_by_name=F('requested_by__name')).first())
    if not r:
        return {}
    return {'command': r['command'], 'reason': r['reason'], 'serialNo': r['serial_no'], 'deviceName': r['device_name'],
            'requestedBy': r['requested_by_name']}


def register_workflow() -> None:
    """Wire the decision handler and the inbox summary (called from DevicesConfig.ready)."""
    from hajiri.workflow.services import register_handler, register_summariser
    register_handler(COMMAND_REQUEST, command_request_decided)
    register_summariser(COMMAND_REQUEST, command_request_summary)


def sync_users(user: AuthUser, device_id) -> dict:
    """Push all current PIN mappings to the device as USERINFO updates."""
    cid = _require(user)
    did = _id(device_id)
    found = list(DeviceUserMap.objects.filter(device_id=did, device__company_id=cid, valid__contains=npt_today(),
                                              employee__status=Employee.Status.ACTIVE)
                 .values_list('device_user_pin', 'employee__name_en'))
    with transaction.atomic():
        DeviceCommand.objects.bulk_create([DeviceCommand(device_id=did, command=userinfo_command(pin, name))
                                           for pin, name in found if PIN_RE.match(pin)])
    return {'queued': len(found)}


# ---------------------------------------------------------------- punches held back by the gateway

QUARANTINE_FIELDS = ('id', 'device_id', 'device_sn', 'device_user_pin', 'employee_id', 'punched_at', 'device_local_time',
                     'local_date', 'direction', 'verify_mode', 'reason', 'detail', 'status', 'received_at', 'decided_at',
                     'decision_note', 'punch_id')
# A punch still this far ahead of the server clock is not accepted: the terminal's clock is wrong.
ACCEPT_FUTURE_SLACK = timedelta(minutes=10)


def _reviewer(user: AuthUser) -> str:
    if not has_module(user, QUARANTINE_MODULE):
        raise ForbiddenError('requires role hr or attendance_admin')
    return company_id_of(user)


def quarantine(user: AuthUser, query: dict) -> dict:
    """Punches the gateway held back instead of counting (future, older than the backlog window, or on a day payroll
    has locked), by status (default pending), newest first, with how many there are of each status."""
    cid = _reviewer(user)
    q = validate(QuarantineQuery, query)
    qs = PunchQuarantine.objects.for_company(cid)
    counts = dict(qs.order_by().values_list('status').annotate(n=Count('*')))
    rows = list(qs.filter(status=q['status']).order_by('-received_at', '-punched_at')
                .values(*QUARANTINE_FIELDS, device_name=F('device__name'), emp_code=F('employee__emp_code'),
                        name_en=F('employee__name_en'), decided_by_name=F('decided_by__name'))[:500])
    return {'punches': rows, 'counts': {s: counts.get(s, 0) for s in PunchQuarantine.Status.values}}


def _current_employee(cid: str, q: PunchQuarantine) -> str | None:
    """Whom the PIN belongs to on the punch's day now (it may have been mapped since the punch arrived), within the
    terminal's company only."""
    emp = (DeviceUserMap.objects.filter(device_id=q.device_id, device_user_pin=q.device_user_pin,
                                        valid__contains=q.local_date, employee__company_id=cid)
           .values_list('employee_id', flat=True).first())
    return str(emp) if emp else None


def _accept_one(user: AuthUser, cid: str, qid: str, note: str | None) -> dict:
    """Move one held punch into punch_event, inside the caller's transaction. Refused while the punch is still in the
    future or its day is locked by payroll (locked attendance is never rewritten); a punch already recorded at that
    instant (another verify mode, or a re-send) is not stored twice."""
    q = PunchQuarantine.objects.for_company(cid).select_for_update().filter(pk=qid).first()
    if q is None:
        raise NotFoundError('punch not found')
    if q.status != PunchQuarantine.Status.PENDING:
        raise ConflictError(f'this punch was already {q.status}')
    if q.punched_at > now() + ACCEPT_FUTURE_SLACK:
        raise ConflictError('this punch is still in the future, so the terminal clock is wrong: reject it and record '
                            'the real time as an attendance correction')
    # Verified as it enters punch_event: a held punch whose gateway signature does not verify was changed after
    # the gateway received it, or did not come from the gateway.
    from hajiri.devices.signatures import FIELDS, punch_signature_status
    signature = punch_signature_status({f: getattr(q, f, None) for f in FIELDS})
    if signature in ('invalid', 'unknown_key', 'untrusted'):
        raise ConflictError(f"this punch's gateway signature does not verify ({signature.replace('_', ' ')}): it was "
                            'changed after the gateway received it, or did not come from the gateway. Reject it.')
    day = q.local_date.isoformat()
    emp = _current_employee(cid, q)
    locked = (is_attendance_locked(emp, day) if emp else
              PayrollPeriod.objects.for_company(cid).filter(attendance_locked_at__isnull=False, start_ad__lte=q.local_date,
                                                            end_ad__gte=q.local_date).exists())
    if locked:
        raise ConflictError(f'attendance for {day} is locked by payroll: unlock it before accepting this punch, or '
                            'reject it')
    lock_device_pin(str(q.device_id), q.device_user_pin)
    window = timedelta(milliseconds=NEAR_DUPLICATE_WINDOW_MS)
    existing = (PunchEvent.objects.filter(device_id=q.device_id, device_user_pin=q.device_user_pin,
                                          punched_at__range=(q.punched_at - window, q.punched_at + window))
                .order_by('punched_at').values_list('id', flat=True).first())
    if existing:
        punch_id = existing
    else:
        punch_id = PunchEvent.objects.create(
            device_id=q.device_id, device_sn=q.device_sn, vendor=q.vendor, device_user_pin=q.device_user_pin,
            employee_id=emp, punched_at=q.punched_at, device_local_time=q.device_local_time, local_date=q.local_date,
            direction=q.direction, verify_mode=q.verify_mode, source=q.source,
            raw={**(q.raw or {}), 'quarantine': {'id': str(q.id), 'reason': q.reason, 'acceptedBy': user.id}},
            gateway_signature=q.gateway_signature, signing_key_id=q.signing_key_id, idempotency_key=q.idempotency_key).id
        if emp:
            at_ms = int(q.punched_at.timestamp() * 1000)
            enqueue_recompute([(emp, d) for d in affected_dates(at_ms, day)], 'punch:quarantine')
    PunchQuarantine.objects.filter(pk=q.pk).update(status=PunchQuarantine.Status.ACCEPTED, decided_by_id=user.id,
                                                   decided_at=Now(), decision_note=note or None, punch_id=punch_id)
    out = {'id': str(q.id), 'status': PunchQuarantine.Status.ACCEPTED, 'punchId': str(punch_id),
           'duplicate': bool(existing), 'employeeId': emp}
    audit('accept', 'punch_quarantine', actor_id=user.id, row_id=str(q.id),
          after={**out, 'reason': q.reason, 'localDate': day, 'note': note or None})
    return out


def accept_punch(user: AuthUser, quarantine_id, body: dict) -> dict:
    cid = _reviewer(user)
    qid = _id(quarantine_id)
    note = (validate(QuarantineDecisionIn, body).get('note') or '').strip()
    with transaction.atomic():
        out = _accept_one(user, cid, qid, note)
    if out['employeeId'] and not out['duplicate']:
        recompute_queued_for(out['employeeId'])
    return out


def accept_punches(user: AuthUser, body: dict) -> dict:
    """Accept several held punches (a terminal's backlog after a long outage); each one commits or fails on its own:
    {'accepted': n, 'results': [{'id', 'status', 'punchId', 'duplicate'} | {'id', 'error'}]}."""
    cid = _reviewer(user)
    b = validate(QuarantineBulkIn, body)
    note = (b.get('note') or '').strip()
    results, employees = [], {}
    for qid in dict.fromkeys(str(i) for i in b['ids']):
        try:
            with transaction.atomic():
                out = _accept_one(user, cid, qid, note)
        except HttpError as e:
            results.append({'id': qid, 'error': e.message})
            continue
        if out['employeeId'] and not out['duplicate']:
            employees[out['employeeId']] = None
        results.append(out)
    for emp in employees:
        recompute_queued_for(emp)
    return {'accepted': sum(1 for r in results if 'error' not in r), 'results': results}


def reject_punch(user: AuthUser, quarantine_id, body: dict) -> dict:
    """Keep a held punch out of attendance for good, with a note saying why (the row itself is never deleted)."""
    cid = _reviewer(user)
    qid = _id(quarantine_id)
    note = (validate(QuarantineDecisionIn, body).get('note') or '').strip()
    if not note:
        raise BadRequestError('a note is required to reject a punch')
    with transaction.atomic():
        q = PunchQuarantine.objects.for_company(cid).select_for_update().filter(pk=qid).first()
        if q is None:
            raise NotFoundError('punch not found')
        if q.status != PunchQuarantine.Status.PENDING:
            raise ConflictError(f'this punch was already {q.status}')
        PunchQuarantine.objects.filter(pk=q.pk).update(status=PunchQuarantine.Status.REJECTED, decided_by_id=user.id,
                                                       decided_at=Now(), decision_note=note)
        audit('reject', 'punch_quarantine', actor_id=user.id, row_id=str(q.id),
              after={'reason': q.reason, 'localDate': q.local_date.isoformat(), 'note': note})
    return {'id': str(q.id), 'status': PunchQuarantine.Status.REJECTED}
