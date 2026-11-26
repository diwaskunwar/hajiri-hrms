"""
Worker categories and labour suppliers.

A worker category is the company's own list: what each category means for payroll, overtime and leave is the
company's configuration, never a statutory rule. `add_starter_categories` adds the usual names (permanent, temporary,
casual, trainee, apprentice, substitute) with neutral settings (paid through payroll, the employee's own overtime flag,
every leave type) for HR to adjust; which of them a plant uses, and with what settings, needs the company's
confirmation.

A contractor is a labour supplier or an individual contractor (kind; hajiri/contractors pays both outside payroll,
with their VAT registration, TDS category and bank details kept here). A labour supplier supplies workers whose
assignment says engagement_type 'contract_labour'. Their
workers are not paid through the company's payroll unless `payrollIncluded` is set. The licence number and validity
are recorded and shown (expired, expiring within LICENCE_WARN_DAYS); nothing is refused because of them.

Rows in use are made inactive, never deleted, so history keeps pointing at real rows.

Public interface:
- list_categories, create_category, update_category, delete_category, add_starter_categories
- list_contractors, create_contractor, update_contractor, delete_contractor, licence_state(row, on)
"""
from __future__ import annotations

from datetime import date, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Count

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, company_id_of, has_module, has_role
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.contractors.directory import set_bank_account
from hajiri.db.models import Contractor, ContractorPayment, ContractRate, EmployeeAssignment, LeaveType, WorkerCategory

from .serializers import CategoryIn, ContractorIn

LICENCE_WARN_DAYS = 30

STARTER_CATEGORIES = (
    ('PERM', 'Permanent', 'Confirmed, regular workers.'),
    ('TEMP', 'Temporary', 'Engaged for a fixed time or a particular piece of work.'),
    ('CASUAL', 'Casual', 'Engaged by the day as needed.'),
    ('TRAINEE', 'Trainee', 'Under training before regular engagement.'),
    ('APPR', 'Apprentice', 'Under an apprenticeship.'),
    ('SUB', 'Substitute (badli)', 'Fills in for an absent regular worker.'),
)


def _reader(user: AuthUser) -> str:
    """HR, payroll and attendance administrators read the lists (rosters, payroll and reports use them)."""
    if not (has_role(user, 'hr') or has_module(user, 'payroll') or has_module(user, 'attendance')):
        raise ForbiddenError('requires role hr')
    return company_id_of(user)


def _hr(user: AuthUser) -> str:
    if not has_role(user, 'hr'):
        raise ForbiddenError('requires role hr')
    return company_id_of(user)


def _sid(r: dict) -> dict:
    return {k: (str(v) if k == 'id' or (k.endswith('_id') and v is not None) else v) for k, v in r.items()}


def _current_counts(company_id: str, column: str) -> dict:
    return dict(EmployeeAssignment.objects.for_company(company_id).filter(valid__contains=npt_today())
                .exclude(**{column: None}).values(column).annotate(n=Count('employee_id')).values_list(column, 'n'))


# ---------------------------------------------------------------- worker categories

CATEGORY_COLS = ('id', 'code', 'name_en', 'name_ne', 'description', 'payroll_eligible', 'ot_eligible', 'leave_codes', 'active')
_CATEGORY_MAP = {'code': 'code', 'nameEn': 'name_en', 'nameNe': 'name_ne', 'description': 'description',
                 'payrollEligible': 'payroll_eligible', 'otEligible': 'ot_eligible', 'leaveCodes': 'leave_codes',
                 'active': 'active'}


def list_categories(user: AuthUser) -> list[dict]:
    company_id = _reader(user)
    people = _current_counts(company_id, 'worker_category_id')
    return [_sid({**r, 'people': people.get(r['id'], 0)})
            for r in WorkerCategory.objects.for_company(company_id).order_by('code').values(*CATEGORY_COLS)]


def _check_leave_codes(company_id: str, codes) -> list[str] | None:
    if codes is None:
        return None
    codes = list(dict.fromkeys(c.strip().upper() for c in codes if c and c.strip()))
    known = set(LeaveType.objects.for_company(company_id).values_list('code', flat=True))
    unknown = [c for c in codes if c not in {k.upper() for k in known}]
    if unknown:
        raise BadRequestError(f"no leave type has the code {', '.join(unknown)}")
    # Stored as the leave types spell them.
    by_upper = {k.upper(): k for k in known}
    return [by_upper[c] for c in codes]


def _category_sets(company_id: str, b: dict) -> dict:
    sets = {col: b[k] for k, col in _CATEGORY_MAP.items() if k in b}
    if 'leave_codes' in sets:
        sets['leave_codes'] = _check_leave_codes(company_id, sets['leave_codes'])
    return sets


def _dup(e: IntegrityError, key: str, what: str, code) -> None:
    if key in str(e):
        raise ConflictError(f'a {what} with the code {code} already exists') from e
    raise e


def create_category(user: AuthUser, body: dict) -> dict:
    company_id = _hr(user)
    b = plain(validate(CategoryIn, body))
    sets = _category_sets(company_id, b)
    try:
        with transaction.atomic():
            row = WorkerCategory.objects.create(company_id=company_id, **sets)
            audit('create', 'worker_category', actor_id=user.id, row_id=str(row.pk), after=b)
    except IntegrityError as e:
        _dup(e, 'worker_category_company_id_code_key', 'worker category', b.get('code'))
    return _sid(WorkerCategory.objects.for_company(company_id).filter(pk=row.pk).values(*CATEGORY_COLS).get())


def update_category(user: AuthUser, id_: str, body: dict) -> dict:
    company_id = _hr(user)
    cid = parse_uuid(id_)
    b = plain(validate(CategoryIn, body, partial=True))
    qs = WorkerCategory.objects.for_company(company_id).filter(pk=cid)
    before = qs.values(*CATEGORY_COLS).first()
    if not before:
        raise NotFoundError('worker category not found')
    sets = _category_sets(company_id, b)
    try:
        with transaction.atomic():
            if sets:
                qs.update(**sets)
            audit('update', 'worker_category', actor_id=user.id, row_id=cid, before=plain(before), after=b)
    except IntegrityError as e:
        _dup(e, 'worker_category_company_id_code_key', 'worker category', b.get('code'))
    return _sid(qs.values(*CATEGORY_COLS).get())


def delete_category(user: AuthUser, id_: str) -> None:
    company_id = _hr(user)
    cid = parse_uuid(id_)
    qs = WorkerCategory.objects.for_company(company_id).filter(pk=cid)
    if not qs.exists():
        raise NotFoundError('worker category not found')
    if EmployeeAssignment.objects.for_company(company_id).filter(worker_category_id=cid).exists():
        raise ConflictError('this worker category is (or was) given to people; make it inactive instead of deleting it')
    with transaction.atomic():
        qs.delete()
        audit('delete', 'worker_category', actor_id=user.id, row_id=cid)


def add_starter_categories(user: AuthUser) -> list[dict]:
    """Add the usual categories the company does not have yet (by code), with neutral settings."""
    company_id = _hr(user)
    have = set(WorkerCategory.objects.for_company(company_id).values_list('code', flat=True))
    with transaction.atomic():
        for code, name, description in STARTER_CATEGORIES:
            if code in have:
                continue
            row = WorkerCategory.objects.create(company_id=company_id, code=code, name_en=name, description=description)
            audit('create', 'worker_category', actor_id=user.id, row_id=str(row.pk),
                  after={'code': code, 'nameEn': name, 'starter': True})
    return list_categories(user)


# ---------------------------------------------------------------- labour suppliers

CONTRACTOR_COLS = ('id', 'code', 'name', 'pan', 'licence_no', 'licence_valid_from', 'licence_valid_to', 'contact_name', 'phone',
                   'email', 'address', 'payroll_included', 'status', 'note', 'kind', 'vat_registered', 'vat_no',
                   'tds_category', 'bank_name', 'bank_branch', 'bank_account_name', 'bank_account_last4')
_CONTRACTOR_MAP = {'code': 'code', 'name': 'name', 'pan': 'pan', 'licenceNo': 'licence_no',
                   'licenceValidFrom': 'licence_valid_from', 'licenceValidTo': 'licence_valid_to', 'contactName': 'contact_name',
                   'phone': 'phone', 'email': 'email', 'address': 'address', 'payrollIncluded': 'payroll_included',
                   'status': 'status', 'note': 'note', 'kind': 'kind', 'vatRegistered': 'vat_registered', 'vatNo': 'vat_no',
                   'tdsCategory': 'tds_category', 'bankName': 'bank_name', 'bankBranch': 'bank_branch',
                   'bankAccountName': 'bank_account_name'}


def licence_state(row: dict, on: date | None = None) -> str:
    """'unknown' (no validity recorded), 'not_yet', 'valid', 'expiring' (within LICENCE_WARN_DAYS) or 'expired'."""
    on = on or npt_today()
    lo, hi = row.get('licence_valid_from'), row.get('licence_valid_to')
    if isinstance(lo, str):
        lo = date.fromisoformat(lo)
    if isinstance(hi, str):
        hi = date.fromisoformat(hi)
    if not lo and not hi:
        return 'unknown'
    if lo and on < lo:
        return 'not_yet'
    if hi and on > hi:
        return 'expired'
    if hi and on > hi - timedelta(days=LICENCE_WARN_DAYS):
        return 'expiring'
    return 'valid'


def _contractor_out(r: dict, workers: dict) -> dict:
    return _sid({**r, 'workers': workers.get(r['id'], 0), 'licence_state': licence_state(r)})


# What payroll and attendance administrators see of a supplier: who it is and whether payroll pays its workers. The
# licence, PAN and contact details stay with HR.
CONTRACTOR_SUMMARY = ('id', 'code', 'name', 'kind', 'payroll_included', 'status', 'workers')


def list_contractors(user: AuthUser) -> list[dict]:
    company_id = _reader(user)
    workers = _current_counts(company_id, 'contractor_id')
    rows = [_contractor_out(r, workers)
            for r in Contractor.objects.for_company(company_id).order_by('code').values(*CONTRACTOR_COLS)]
    if has_role(user, 'hr'):
        return rows
    return [{k: r[k] for k in CONTRACTOR_SUMMARY} for r in rows]


def _contractor_sets(b: dict) -> dict:
    return {col: b[k] for k, col in _CONTRACTOR_MAP.items() if k in b}


def _audited(b: dict) -> dict:
    """The body as the audit log keeps it: the bank account number never appears, only that it changed."""
    return {k: ('(changed)' if k == 'bankAccount' else v) for k, v in b.items()}


def _check_kind(b: dict, before: dict | None) -> None:
    """An individual contractor has no workers placed here, so payroll never pays them either."""
    kind = b.get('kind', (before or {}).get('kind') or Contractor.Kind.LABOUR_SUPPLIER)
    if kind == Contractor.Kind.INDIVIDUAL and b.get('payrollIncluded', (before or {}).get('payroll_included')):
        raise BadRequestError('an individual contractor is not paid through payroll')


def _check_dates(lo, hi) -> None:
    if lo and hi and str(hi) < str(lo):
        raise BadRequestError('the licence cannot end before it starts')


def create_contractor(user: AuthUser, body: dict) -> dict:
    company_id = _hr(user)
    b = plain(validate(ContractorIn, body))
    _check_dates(b.get('licenceValidFrom'), b.get('licenceValidTo'))
    _check_kind(b, None)
    try:
        with transaction.atomic():
            row = Contractor.objects.create(company_id=company_id, **_contractor_sets(b))
            if 'bankAccount' in b:
                set_bank_account(company_id, str(row.pk), b['bankAccount'])
            audit('create', 'contractor', actor_id=user.id, row_id=str(row.pk), after=_audited(b))
    except IntegrityError as e:
        _dup(e, 'contractor_company_id_code_key', 'labour supplier', b.get('code'))
    return _contractor_out(Contractor.objects.for_company(company_id).filter(pk=row.pk).values(*CONTRACTOR_COLS).get(), {})


def update_contractor(user: AuthUser, id_: str, body: dict) -> dict:
    company_id = _hr(user)
    cid = parse_uuid(id_)
    b = plain(validate(ContractorIn, body, partial=True))
    qs = Contractor.objects.for_company(company_id).filter(pk=cid)
    before = qs.values(*CONTRACTOR_COLS).first()
    if not before:
        raise NotFoundError('labour supplier not found')
    _check_dates(b.get('licenceValidFrom', before['licence_valid_from']), b.get('licenceValidTo', before['licence_valid_to']))
    _check_kind(b, before)
    if b.get('kind') == Contractor.Kind.INDIVIDUAL and before['kind'] != Contractor.Kind.INDIVIDUAL and \
            EmployeeAssignment.objects.for_company(company_id).filter(contractor_id=cid).exists():
        raise ConflictError('workers of this supplier are (or were) placed here, so it stays a labour supplier')
    try:
        with transaction.atomic():
            if _contractor_sets(b):
                qs.update(**_contractor_sets(b))
            if 'bankAccount' in b:
                set_bank_account(company_id, cid, b['bankAccount'])
            audit('update', 'contractor', actor_id=user.id, row_id=cid, before=plain(before), after=_audited(b))
    except IntegrityError as e:
        _dup(e, 'contractor_company_id_code_key', 'labour supplier', b.get('code'))
    return _contractor_out(qs.values(*CONTRACTOR_COLS).get(), _current_counts(company_id, 'contractor_id'))


def delete_contractor(user: AuthUser, id_: str) -> None:
    company_id = _hr(user)
    cid = parse_uuid(id_)
    qs = Contractor.objects.for_company(company_id).filter(pk=cid)
    if not qs.exists():
        raise NotFoundError('labour supplier not found')
    if EmployeeAssignment.objects.for_company(company_id).filter(contractor_id=cid).exists():
        raise ConflictError('workers of this supplier are (or were) placed here; make it inactive instead of deleting it')
    if ContractorPayment.objects.for_company(company_id).filter(contractor_id=cid).exists() or \
            ContractRate.objects.for_company(company_id).filter(contractor_id=cid).exists():
        raise ConflictError('this contractor has payments or rates; make it inactive instead of deleting it')
    with transaction.atomic():
        qs.delete()
        audit('delete', 'contractor', actor_id=user.id, row_id=cid)
