"""
Shop-floor access ("sign-in without an
email for workers"): ways for workers without a phone or an e-mail habit to punch and sign in.

* Branch device PINs: a terminal user number that holds on every terminal of a branch (branch_device_user), so a
  plant maps a worker once. The terminal's own mapping still wins (the gateway falls back to this one). From today on
  only: past punches are never re-attributed through it.
* Sign-in PIN: a random 6-digit PIN for signing in with the employee code, only for accounts that have the employee
  role alone (anyone with more rights signs in with their password). Ten wrong secrets in a row through the
  employee-code sign-in retire it; HR issues a new one.

PINs are generated here, shown once in the response to the HR user who issued them (to hand over or
print), and never stored or logged in clear: PINs only as password hashes (core/crypto.hash_password
through `_hash_secret`, the only place this module hashes; pepper ids and rehashing as for passwords). A hash in an
older format is rewritten when its PIN next checks out.
Nobody issues their own.

Sign-in with the employee code (`login_with_code`, called by POST /api/v1/auth/login/code) has the e-mail sign-in's
rules: the same limiter buckets for the account, the same password check (core/auth.password_matches), account lock,
leaver rule, rehash and two-step challenge (core/auth.finish_sign_in) and one generic refusal whatever went wrong. The
secret is checked as the password and as the sign-in PIN every time (against a dummy hash where there is none), so the
time taken tells nothing.

Public interface:
- shop_floor(user, employee_id)
- issue_sign_in_pin(user, employee_id) -> {'pin'}; remove_sign_in_pin(user, employee_id)
- set_device_pin(user, employee_id, body); end_device_pin(user, employee_id, body)
- employee_only(account) -> bool
- login_with_code(account, secret, meta, refuse=False) -> LoginResult
"""
from __future__ import annotations

import re
import secrets
from datetime import date

from django.db import IntegrityError, transaction
from django.db.backends.postgresql.psycopg_any import DateRange
from django.db.models import F, Q
from django.db.models.functions import Now

from hajiri.core.audit import audit
from hajiri.core.auth import SELF_ACTION, AuthUser, assert_not_self, company_id_of, has_module, has_role
from hajiri.core.clock import npt_today
from hajiri.core.crypto import dummy_password_hash, hash_password, needs_rehash, verify_password
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.db.models import (
    Branch, BranchDeviceUser, CompanyMembership, Employee, GroupMember, SignInPin,
)

INVALID_CODE_LOGIN = 'invalid employee code, PIN or password'
SIGN_IN_PIN_MAX_FAILS = 10


# ---------------------------------------------------------------- helpers

def _hash_secret(secret: str) -> str:
    """The one place this module hashes a secret (a sign-in PIN): the password hash."""
    return hash_password(secret)


def _weak_pin(pin: str) -> bool:
    """PINs anyone would guess first are refused."""
    if re.fullmatch(r'(\d)\1+', pin):
        return True
    digits = [int(c) for c in pin]
    up = all(i == 0 or d == (digits[i - 1] + 1) % 10 for i, d in enumerate(digits))
    down = all(i == 0 or d == (digits[i - 1] + 9) % 10 for i, d in enumerate(digits))
    return up or down or pin in ('1212', '2580', '0852', '1122', '112233', '121212', '123123')


def _new_pin() -> str:
    while True:
        pin = f'{secrets.randbelow(10 ** 6):06d}'
        if not _weak_pin(pin):
            return pin


def _attendance_admin(user: AuthUser) -> str:
    if not has_module(user, 'attendance'):
        raise ForbiddenError('requires role hr or attendance_admin')
    return company_id_of(user)


def _employee(company_id: str, employee_id: str, *, active: bool = True) -> dict:
    qs = Employee.objects.for_company(company_id).filter(pk=parse_uuid(employee_id))
    if active:
        qs = qs.filter(status=Employee.Status.ACTIVE)
    e = qs.values('id', 'emp_code', 'name_en', 'company_id').first()
    if not e:
        raise NotFoundError('employee not found')
    return e


def _tell(company_id: str, employee_id, template: str, title: str, body: str) -> None:
    from hajiri.notifications.service import notify, user_id_for_employee
    uid = user_id_for_employee(str(employee_id))
    if uid:
        notify(company_id=str(company_id), user_id=uid, employee_id=str(employee_id), template=template, title=title, body=body)


# ---------------------------------------------------------------- what a person has

def shop_floor(user: AuthUser, employee_id: str) -> dict:
    """The person's shop-floor access: sign-in PIN and branch device PINs (never a secret)."""
    from hajiri.core.identity import account_for_employee
    company_id = _attendance_admin(user)
    e = _employee(company_id, employee_id, active=False)
    account = account_for_employee(e['id'])
    pin = SignInPin.objects.filter(user_id=account.pk).values('issued_at', 'retired_at').first() if account else None
    today = npt_today()
    pins = (BranchDeviceUser.objects.for_company(company_id).filter(employee_id=e['id'])
            .filter(Q(valid__contains=today) | Q(valid__startswith__gt=today)).order_by('branch__name_en', 'valid__startswith')
            .values('branch_id', 'branch__name_en', 'device_user_pin', 'valid'))
    return {
        'account': {'exists': account is not None, 'employeeOnly': bool(account and employee_only(account)),
                    'active': bool(account and account.status == account.Status.ACTIVE)},
        'signInPin': ({'issuedAt': pin['issued_at'], 'retiredAt': pin['retired_at']} if pin else None),
        'devicePins': [{'branchId': str(r['branch_id']), 'branchName': r['branch__name_en'], 'pin': r['device_user_pin'],
                        'validFrom': r['valid'].lower, 'validTo': r['valid'].upper} for r in pins],
    }


# ---------------------------------------------------------------- sign-in PIN

def employee_only(account) -> bool:
    """Whether the account has no rights beyond the employee role, in any company or group."""
    if set(account.roles or ()) - {'employee'}:
        return False
    if GroupMember.objects.filter(user_id=account.pk).exists():
        return False
    # Every company of the account on purpose: rights anywhere mean signing in with the password (tenancy baseline).
    return not any(set(r or ()) - {'employee'} for r in
                   CompanyMembership.objects.filter(user_id=account.pk).values_list('roles', flat=True))


def _account_of(company_id: str, employee_id: str):
    from hajiri.core.identity import account_for_employee
    e = _employee(company_id, employee_id)
    account = account_for_employee(e['id'])
    if account is None:
        raise BadRequestError('this person has no Hajiri account yet; create one under Users first')
    return e, account


def issue_sign_in_pin(user: AuthUser, employee_id: str) -> dict:
    """A new random sign-in PIN for the person's account, returned once (HR). Only for accounts with the employee
    role alone; issuing replaces an earlier PIN, retired or not."""
    if not has_role(user, 'hr'):
        raise ForbiddenError('requires role hr or admin')
    company_id = company_id_of(user)
    e, account = _account_of(company_id, employee_id)
    assert_not_self(user, e['id'])
    if str(account.pk) == str(user.id):
        raise ForbiddenError(SELF_ACTION)
    if account.status != account.Status.ACTIVE:
        raise BadRequestError('this account is disabled')
    if not employee_only(account):
        raise BadRequestError('a sign-in PIN is only for accounts with the employee role alone; others sign in with their password')
    pin = _new_pin()
    hashed = _hash_secret(pin)
    with transaction.atomic():
        SignInPin.objects.update_or_create(
            user_id=account.pk, create_defaults={'pin_hash': hashed, 'issued_by_id': user.id},
            defaults={'pin_hash': hashed, 'failed_count': 0, 'retired_at': None, 'issued_at': Now(), 'issued_by_id': user.id})
        audit('sign_in_pin_issued', 'sign_in_pin', actor_id=user.id, row_id=str(account.pk), after={'employeeId': str(e['id'])})
        _tell(company_id, e['id'], 'auth.sign_in_pin_issued', 'New sign-in PIN',
              'HR issued you a PIN to sign in to Hajiri with your employee code. If you did not ask for it, tell HR.')
    return {'pin': pin, 'employee': {'empCode': e['emp_code'], 'name': e['name_en']}}


def remove_sign_in_pin(user: AuthUser, employee_id: str) -> None:
    if not has_role(user, 'hr'):
        raise ForbiddenError('requires role hr or admin')
    e, account = _account_of(company_id_of(user), employee_id)
    with transaction.atomic():
        if not SignInPin.objects.filter(user_id=account.pk).delete()[0]:
            raise NotFoundError('this person has no sign-in PIN')
        audit('sign_in_pin_removed', 'sign_in_pin', actor_id=user.id, row_id=str(account.pk))


# Not atomic: failed attempts must stay counted when the error is raised.
def login_with_code(account, secret: str, meta, *, refuse: bool = False):
    """The first sign-in step with an employee code (the account core/identity.find_account found, or None) and its
    PIN or password; then exactly as e-mail sign-in (core/auth.finish_sign_in, which rewrites an older password hash
    when the password matched). An older sign-in PIN hash is rewritten the same way once the sign-in succeeds."""
    from hajiri.core import auth
    pin = (SignInPin.objects.filter(user_id=account.pk, retired_at__isnull=True).values('pin_hash').first()
           if account is not None else None)
    usable = bool(pin) and employee_only(account)
    password_ok = auth.password_matches(account, secret)
    pin_ok = verify_password(secret, pin['pin_hash'] if usable else dummy_password_hash()) and usable
    ok = account is not None and (password_ok or pin_ok)
    if account is not None and pin and not ok:
        _pin_failed(account)
    result = auth.finish_sign_in(account, ok, meta, refuse=refuse, invalid=INVALID_CODE_LOGIN,
                                 password=secret if password_ok else None)
    if pin:
        SignInPin.objects.filter(user_id=account.pk, retired_at__isnull=True, failed_count__gt=0).update(failed_count=0)
    if pin_ok and needs_rehash(pin['pin_hash']):
        with transaction.atomic():
            if SignInPin.objects.filter(user_id=account.pk, pin_hash=pin['pin_hash']).update(pin_hash=_hash_secret(secret)):
                audit('sign_in_pin_rehash', 'sign_in_pin', actor_id=str(account.pk), row_id=str(account.pk))
    return result


def _pin_failed(account) -> None:
    SignInPin.objects.filter(user_id=account.pk, retired_at__isnull=True).update(failed_count=F('failed_count') + 1)
    if SignInPin.objects.filter(user_id=account.pk, retired_at__isnull=True,
                                failed_count__gte=SIGN_IN_PIN_MAX_FAILS).update(retired_at=Now()):
        audit('sign_in_pin_retired', 'sign_in_pin', actor_id=None, row_id=str(account.pk),
              after={'failedAttempts': SIGN_IN_PIN_MAX_FAILS})
        from hajiri.notifications.service import notify
        notify(company_id=account.company_id and str(account.company_id), user_id=str(account.pk),
               template='auth.sign_in_pin_retired', title='Your sign-in PIN was turned off',
               body=(f'After {SIGN_IN_PIN_MAX_FAILS} wrong attempts in a row to sign in with your employee code, your '
                     'sign-in PIN no longer works. Ask HR for a new one. If this was not you, tell HR.'))


# ---------------------------------------------------------------- branch device PINs

def _device_body(company_id: str, body: dict, *, with_pin: bool) -> tuple[str, str | None, date]:
    from .serializers import DevicePinIn
    b = plain(validate(DevicePinIn, body))
    if with_pin and not b.get('pin'):
        raise BadRequestError('pin is required')
    if not Branch.objects.for_company(company_id).filter(pk=b['branchId']).exists():
        raise NotFoundError('branch not found')
    start = date.fromisoformat(b['from'])
    if start < npt_today():
        raise BadRequestError('a branch device PIN applies from today on; past punches are not re-attributed through it')
    return b['branchId'], b.get('pin'), start


def _end_at(qs, start: date) -> None:
    """End these mappings at `start`: later ones go, one running on `start` stops the day before."""
    qs.filter(valid__startswith__gte=start).delete()
    for r in qs.filter(valid__contains=start).values('device_user_pin', 'valid'):
        qs.filter(device_user_pin=r['device_user_pin'], valid=r['valid']).update(valid=DateRange(r['valid'].lower, start))


def set_device_pin(user: AuthUser, employee_id: str, body: dict) -> dict:
    """The person's terminal user number on every terminal of a branch, from a date on (today or later)."""
    company_id = _attendance_admin(user)
    e = _employee(company_id, employee_id)
    branch_id, pin, start = _device_body(company_id, body, with_pin=True)
    taken = (BranchDeviceUser.objects.for_company(company_id)
             .filter(branch_id=branch_id, device_user_pin=pin, valid__overlap=DateRange(start, None))
             .exclude(employee_id=e['id']).values('employee__emp_code', 'valid').first())
    if taken:
        raise ConflictError(f"terminal user {pin} is used at this branch by {taken['employee__emp_code']} from "
                            f"{taken['valid'].lower.isoformat()}; end that first")
    try:
        with transaction.atomic():
            _end_at(BranchDeviceUser.objects.for_company(company_id).filter(employee_id=e['id'], branch_id=branch_id), start)
            BranchDeviceUser.objects.create(branch_id=branch_id, device_user_pin=pin, employee_id=e['id'],
                                            valid=DateRange(start, None), created_by_id=user.id)
            audit('branch_device_pin_set', 'branch_device_user', actor_id=user.id, row_id=str(e['id']),
                  after={'branchId': branch_id, 'pin': pin, 'from': start.isoformat()})
    except IntegrityError as err:
        if 'branch_device_user' in str(err):
            raise ConflictError(f'terminal user {pin} is already used at this branch from that date') from err
        raise
    return shop_floor(user, employee_id)


def end_device_pin(user: AuthUser, employee_id: str, body: dict) -> dict:
    """Stop the person's branch device PIN from a date (today or later)."""
    company_id = _attendance_admin(user)
    e = _employee(company_id, employee_id, active=False)
    branch_id, _, start = _device_body(company_id, body, with_pin=False)
    mine = BranchDeviceUser.objects.for_company(company_id).filter(employee_id=e['id'], branch_id=branch_id)
    if not mine.filter(valid__overlap=DateRange(start, None)).exists():
        raise NotFoundError('no branch device PIN to end from that date')
    with transaction.atomic():
        _end_at(mine, start)
        audit('branch_device_pin_ended', 'branch_device_user', actor_id=user.id, row_id=str(e['id']),
              after={'branchId': branch_id, 'from': start.isoformat()})
    return shop_floor(user, employee_id)
