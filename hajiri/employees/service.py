"""
The employee master: list, read, sensitive fields, create, edit with
effective-dated assignments and field history, CSV import, assignment history and the employee-visible audit trail.
Everything is scoped to the ACTIVE company; an employee of another company is not found.
"""
from __future__ import annotations

import csv
import io
from datetime import date

from django.db import IntegrityError, transaction
from django.db.backends.postgresql.psycopg_any import DateRange
from django.db.models import (BooleanField, Case, DateField, ExpressionWrapper, F, FilteredRelation, Func, OuterRef, Q,
                              Subquery, When)
from django.db.models.functions import Coalesce, Now, TruncDate

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, assert_manages, assert_not_self, company_id_of, has_role, manages
from hajiri.core.blind_index import pan_index, pan_index_candidates
from hajiri.core.clock import NPT, npt_today
from hajiri.core.crypto import field_cipher
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError, ValidationError
from hajiri.people import labour
from hajiri.core.users import assert_may_close_account
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.db.models import (AppUser, AuditLog, Branch, Designation, Employee, EmployeeAssignment, OrgUnit, Shift,
                              ShiftAssignment)

from .filters import EmployeeFilter
from .serializers import EMPLOYMENT_TYPES, EmployeeIn, EmployeeListQuery  # noqa: F401

PAN_RE = r'^\d{9}$'
Status = Employee.Status

PUBLIC_FIELDS = ('id', 'company_id', 'emp_code', 'name_en', 'name_ne', 'gender', 'dob', 'marital_status', 'join_date', 'exit_date',
                 'designation', 'grade', 'phone', 'email', 'ot_eligible', 'work_from_home', 'weekly_off_days', 'status', 'regime',
                 'ssf_id', 'pf_id', 'cit_id', 'bank_code', 'bank_branch', 'bank_account_last4', 'is_resident', 'remote_area_class',
                 'disability', 'festival_month', 'probation_end', 'created_at', 'has_pan', 'branch_id', 'org_unit_id',
                 'manager_id', 'employment_type', 'shift_id', 'worker_category_id', 'engagement_type', 'contractor_id')
_IDS = ('id', 'company_id', 'branch_id', 'org_unit_id', 'manager_id', 'shift_id', 'worker_category_id', 'contractor_id')

# Specialist admins need the employee list and cards (not PAN, bank or edits) to do payroll and attendance work.
READ_ALL = ('payroll_admin', 'attendance_admin')

# Statutory ids, bank details and the personal fields tax and the law need (date of birth, marital
# status, disability) go to HR and payroll, and to the employee themselves; managers and attendance admins read the
# work fields of the list and the employee page.
PERSONAL_FIELDS = frozenset({'dob', 'marital_status', 'disability', 'ssf_id', 'pf_id', 'cit_id', 'bank_code', 'bank_branch',
                             'bank_account_last4', 'has_pan', 'regime', 'is_resident', 'remote_area_class', 'festival_month'})
PERSONAL_ROLES = ('hr', 'payroll_admin')


def shaped(user: AuthUser, row: dict) -> dict:
    """An employee row as this user may read it (PERSONAL_FIELDS only for HR, payroll and the employee)."""
    if has_role(user, *PERSONAL_ROLES) or (user.employee_id and str(user.employee_id) == row.get('id')):
        return row
    return {k: v for k, v in row.items() if k not in PERSONAL_FIELDS}


def _row(r: dict | None) -> dict | None:
    if r is None:
        return None
    for k in _IDS:
        if r.get(k) is not None:
            r[k] = str(r[k])
    r['weekly_off_days'] = list(r.get('weekly_off_days') or [])
    return r


def public_rows(qs=None, today: date | None = None):
    """Employees as the TS route returns them (PUBLIC_COLS): the record, whether a PAN is on file, today's assignment
    (a LEFT JOIN on the period covering today) and today's shift."""
    today = today or npt_today()
    qs = Employee.objects.all() if qs is None else qs
    shift = ShiftAssignment.objects.filter(employee=OuterRef('pk'), valid__contains=today).values('shift_id')[:1]
    return (qs.annotate(a=FilteredRelation('employee_assignments', condition=Q(employee_assignments__valid__contains=today)))
            .annotate(has_pan=ExpressionWrapper(Q(pan_enc__isnull=False), output_field=BooleanField()),
                      branch_id=F('a__branch_id'), org_unit_id=F('a__org_unit_id'), manager_id=F('a__manager_id'),
                      employment_type=F('a__employment_type'), shift_id=Subquery(shift),
                      # Industrial baseline: contract labour and the worker category stay visible in lists.
                      worker_category_id=F('a__worker_category_id'), engagement_type=F('a__engagement_type'),
                      contractor_id=F('a__contractor_id'))
            .values(*PUBLIC_FIELDS))


def _d(s) -> date | None:
    return date.fromisoformat(s) if isinstance(s, str) else s


_REFS = ((Shift, 'shiftId', 'shift'), (Branch, 'branchId', 'branch'), (OrgUnit, 'orgUnitId', 'org unit'), (Employee, 'managerId', 'manager'))


def validate_refs(company_id: str, b: dict, self_id: str | None = None) -> None:
    """Referenced records (shift, branch, org unit, manager) must belong to the caller's company; dates must be sane."""
    for model, key, label in _REFS:
        if b.get(key) and not model.objects.for_company(company_id).filter(pk=b[key]).exists():
            raise BadRequestError(f'{label} does not exist in your company')
    if b.get('managerId') and self_id and b['managerId'] == self_id:
        raise BadRequestError('an employee cannot be their own manager')
    if b.get('joinDate') and b.get('exitDate') and b['exitDate'] < b['joinDate']:
        raise BadRequestError('exit date cannot be before join date')
    if b.get('probationEnd') and b.get('joinDate') and b['probationEnd'] < b['joinDate']:
        raise BadRequestError('probation end cannot be before join date')
    # Labour Act 2074 Sec 13: at most six months of probation (hajiri.people.labour).
    labour.check_probation_end(_d(b.get('joinDate')), _d(b.get('probationEnd')))


def link_designation(employee_id: str) -> None:
    """Keep designation_id in step with the free-text designation: link it to the catalogue entry of the same name, if any."""
    match = (Designation.objects.filter(company=OuterRef('company'), name_en__iexact=OuterRef('designation'))
             .order_by('-active').values('id')[:1])
    Employee.objects.filter(pk=employee_id).update(designation_ref=Subquery(match))


def pan_owner(company_id: str, pan: str, except_id: str | None = None) -> str | None:
    """emp_code of the employee already holding this PAN in the company (other than except_id), via the blind index."""
    qs = Employee.objects.for_company(company_id).filter(pan_bidx__in=pan_index_candidates(pan))
    if except_id:
        qs = qs.exclude(pk=except_id)
    return qs.values_list('emp_code', flat=True).first()


def assert_pan_free(company_id: str, pan: str, except_id: str | None = None) -> None:
    owner = pan_owner(company_id, pan, except_id)
    if owner:
        raise ConflictError(f'this PAN is already recorded for employee {owner}')


def _list_query(query: dict | None) -> dict:
    return plain(validate(EmployeeListQuery, {k: v for k, v in (query or {}).items() if v not in (None, '')}))


def current_or_latest_placement(on: date):
    """The employee's assignment on a date, else their latest one, so someone who has left keeps the branch and
    department they last worked in. A subquery base on OuterRef('pk'): `.values('branch_id')[:1]`."""
    return (EmployeeAssignment.objects.filter(employee=OuterRef('pk'))
            .order_by(ExpressionWrapper(Q(valid__contains=on), output_field=BooleanField()).desc(),
                      Func(F('valid'), function='lower', output_field=DateField()).desc()))


def joined_on():
    """When someone joined: the join date, or the day their record was created when none is set (Insights' count)."""
    return Coalesce('join_date', TruncDate('created_at', tzinfo=NPT))


def exited_on():
    """When someone left: the exit date, or the day the record was marked exited when none is set (Insights' count)."""
    return Case(When(exit_date__isnull=False, then=F('exit_date')),
                When(status=Employee.Status.EXITED, then=TruncDate('updated_at', tzinfo=NPT)),
                default=None, output_field=DateField())


def with_placement_and_dates(qs, on: date):
    """Employees with `placed_branch`, `placed_unit` (current_or_latest_placement), `joined` and `exited`: the facts
    Insights counts people by, so a list filtered on them shows exactly the people behind an Insights number."""
    placement = current_or_latest_placement(on)
    return qs.annotate(placed_branch=Subquery(placement.values('branch_id')[:1]),
                       placed_unit=Subquery(placement.values('org_unit_id')[:1]),
                       joined=joined_on(), exited=exited_on())


def units_under(company_id: str, unit_id: str) -> set[str]:
    """A department and every unit below it in the company's org tree (small: one query, walked here)."""
    children: dict[str, list[str]] = {}
    for uid, parent in OrgUnit.objects.for_company(company_id).values_list('id', 'parent_id'):
        if parent:
            children.setdefault(str(parent), []).append(str(uid))
    out, todo = set(), [str(unit_id)]
    while todo:
        u = todo.pop()
        if u not in out:
            out.add(u)
            todo.extend(children.get(u, ()))
    return out


def employees_queryset(user: AuthUser, query: dict | None = None):
    """The employee list as a queryset (values rows in the PUBLIC_COLS shape, ordered by code): HR and the payroll and
    attendance admins see the whole active company; a manager the people they manage and themselves. Branch,
    department and join or exit dates narrow it the way Insights counts people."""
    if not has_role(user, 'hr', 'manager', *READ_ALL):
        raise ForbiddenError(f"requires role {' or '.join(('hr', 'manager', *READ_ALL))}")
    q = _list_query(query)
    if q.get('pan') and not has_role(user, 'hr'):
        raise ForbiddenError('PAN lookup requires HR')
    company_id = company_id_of(user)
    qs = with_placement_and_dates(Employee.objects.for_company(company_id), npt_today())
    if not has_role(user, 'hr', *READ_ALL):
        qs = qs.filter(Q(pk=user.employee_id) | manages(user.employee_id)) if user.employee_id else qs.none()
    if q.get('orgUnitId'):
        # A department of another company has no units here: the list is empty, never another company's people.
        qs = (qs.filter(placed_unit=q['orgUnitId']) if q.get('orgUnitOnly')
              else qs.filter(placed_unit__in=units_under(company_id, q['orgUnitId'])))
    return EmployeeFilter(q, queryset=public_rows(qs)).qs.order_by('emp_code')


def list_employees(user: AuthUser, query: dict | None = None) -> list[dict]:
    """HR (and the payroll and attendance admins, read-only) list the whole company; a manager lists the people they
    manage and themselves."""
    qs = employees_queryset(user, query)
    out = [shaped(user, _row(r)) for r in qs]
    if (query or {}).get('pan'):
        audit('pan_lookup', 'employee', actor_id=user.id, after={'matches': len(out)})
    return out


def _public(id_: str, company_id: str | None = None) -> dict | None:
    qs = Employee.objects.filter(pk=id_) if company_id is None else Employee.objects.for_company(company_id).filter(pk=id_)
    return _row(public_rows(qs).first())


def get_employee(user: AuthUser, id_: str) -> dict:
    """One employee for the employee page: the list row plus the names of today's branch, department and manager
    (the page showed ids, and no current manager or department)."""
    id_ = parse_uuid(str(id_))
    if not has_role(user, *READ_ALL):
        assert_manages(user, id_)
    emp = _public(id_, user.company_id)
    if not emp:
        raise NotFoundError('employee not found')
    return {**shaped(user, emp), **placement_names(user.company_id, emp)}


def placement_names(company_id: str, emp: dict) -> dict:
    def name(model, pk):
        return model.objects.for_company(company_id).filter(pk=pk).values_list('name_en', flat=True).first() if pk else None
    return {'branch_name': name(Branch, emp['branch_id']), 'org_unit_name': name(OrgUnit, emp['org_unit_id']),
            'manager_name': name(Employee, emp['manager_id'])}


def _require_hr(user: AuthUser) -> None:
    if not has_role(user, 'hr'):
        raise ForbiddenError('requires role hr')


def sensitive(user: AuthUser, id_: str) -> dict:
    """Sensitive fields (PAN, full bank account) decrypted on demand, HR only, audited."""
    _require_hr(user)
    id_ = parse_uuid(str(id_))
    row = Employee.objects.for_company(user.company_id).filter(pk=id_).values('pan_enc', 'bank_account_enc').first()
    if not row:
        raise NotFoundError('employee not found')
    audit('read_sensitive', 'employee', actor_id=user.id, row_id=id_)
    c = field_cipher()
    return {'pan': c.decrypt(bytes(row['pan_enc']), f'employee:{id_}:pan') if row['pan_enc'] else None,
            'bankAccount': c.decrypt(bytes(row['bank_account_enc']), f'employee:{id_}:bank') if row['bank_account_enc'] else None}


def _audit_fields(b: dict) -> dict:
    """What the audit log keeps of an employee change: which fields, never their values. The audit log is
    immutable and kept longer than the record itself, so a name, date of birth, phone or bank detail copied into it
    could never be corrected or deleted. The values, masked where secret, are in the record's field history
    (employee_field_history), which the profile's History tab shows."""
    return {'fields': sorted(k for k, v in b.items() if v is not None and v != '')}


def _secrets(id_: str, b: dict) -> dict:
    """Encrypted PAN (with its blind index) and bank account for an employee row; the AAD names the row."""
    c = field_cipher()
    out = {}
    if b.get('pan'):
        out.update(pan_enc=c.encrypt(b['pan'], f'employee:{id_}:pan'), pan_bidx=pan_index(b['pan']))
    if b.get('bankAccount'):
        out.update(bank_account_enc=c.encrypt(b['bankAccount'], f'employee:{id_}:bank'), bank_account_last4=b['bankAccount'][-4:])
    return out


def create_employee(user: AuthUser, body: dict) -> str:
    from hajiri.lifecycle.service import auto_start_onboarding
    from hajiri.people.career import record_career_event
    _require_hr(user)
    company_id = company_id_of(user)
    b = clean_body(plain(validate(EmployeeIn, body)))
    validate_refs(company_id, b)
    if b.get('pan'):
        assert_pan_free(company_id, b['pan'])
    from hajiri.workforce.work_week import defaults_for
    start = defaults_for(company_id, b.get('branchId'))   # company / branch defaults unless the form says otherwise
    if 'shiftId' not in b and start['shiftId']:
        b['shiftId'] = start['shiftId']
    with transaction.atomic():
        emp = Employee.objects.create(
            company_id=company_id, emp_code=b['empCode'], name_en=b['nameEn'], name_ne=b.get('nameNe'), gender=b.get('gender'),
            dob=b.get('dob'), marital_status=b.get('maritalStatus'), join_date=b.get('joinDate'), designation=b.get('designation'),
            grade=b.get('grade'), phone=b.get('phone'), email=b.get('email'), ot_eligible=b.get('otEligible', True),
            weekly_off_days=b.get('weeklyOffDays', start['weeklyOffDays']), regime=b.get('regime', Employee.Regime.SSF), ssf_id=b.get('ssfId'),
            pf_id=b.get('pfId'), cit_id=b.get('citId'), bank_code=b.get('bankCode'), bank_branch=b.get('bankBranch'),
            is_resident=b.get('isResident', True), remote_area_class=b.get('remoteAreaClass'), disability=b.get('disability', False),
            festival_month=b.get('festivalMonth'), probation_end=b.get('probationEnd'), work_from_home=b.get('workFromHome', False))
        id_ = str(emp.pk)
        secrets = _secrets(id_, b)
        if secrets:
            Employee.objects.filter(pk=id_).update(**secrets)
        frm = _d(b.get('joinDate')) or npt_today()
        EmployeeAssignment.objects.create(employee_id=id_, valid=DateRange(frm, None), branch_id=b.get('branchId'),
                                          org_unit_id=b.get('orgUnitId'), manager_id=b.get('managerId'),
                                          employment_type=b.get('employmentType', EmployeeAssignment.EmploymentType.REGULAR))
        if b.get('shiftId'):
            ShiftAssignment.objects.create(employee_id=id_, shift_id=b['shiftId'], valid=DateRange(frm, None))
        if b.get('designation'):
            link_designation(id_)
        details = {**({'designation': b['designation']} if b.get('designation') else {}), **({'grade': b['grade']} if b.get('grade') else {})}
        record_career_event(company_id=company_id, employee_id=id_, kind='hire', effective_date=frm, details=details, actor_id=user.id)
        audit('create', 'employee', actor_id=user.id, row_id=id_, after=_audit_fields(b))
        auto_start_onboarding(company_id, id_, b.get('joinDate') or npt_today().isoformat(), user.id)
    return id_


_PATCH_MAP = [
    ('empCode', 'emp_code'), ('nameEn', 'name_en'), ('nameNe', 'name_ne'), ('gender', 'gender'), ('dob', 'dob'), ('maritalStatus', 'marital_status'),
    ('joinDate', 'join_date'), ('exitDate', 'exit_date'), ('designation', 'designation'), ('grade', 'grade'), ('phone', 'phone'), ('email', 'email'),
    ('otEligible', 'ot_eligible'), ('workFromHome', 'work_from_home'), ('weeklyOffDays', 'weekly_off_days'), ('regime', 'regime'),
    ('ssfId', 'ssf_id'), ('pfId', 'pf_id'), ('citId', 'cit_id'), ('bankCode', 'bank_code'), ('bankBranch', 'bank_branch'),
    ('isResident', 'is_resident'), ('remoteAreaClass', 'remote_area_class'), ('disability', 'disability'), ('festivalMonth', 'festival_month'),
    ('probationEnd', 'probation_end'),
]


def _move_shift(id_: str, shift_id: str | None, today: date) -> None:
    """Effective-dated: the current shift ends yesterday and the new one starts today (no new one when cleared)."""
    periods = ShiftAssignment.objects.filter(employee_id=id_)
    cur = periods.filter(valid__contains=today, valid__startswith__lt=today).values_list('valid', flat=True).first()
    if cur:
        periods.filter(valid__contains=today, valid__startswith__lt=today).update(valid=DateRange(cur.lower, today))
    periods.filter(valid__startswith=today).delete()
    if shift_id:
        ShiftAssignment.objects.create(employee_id=id_, shift_id=shift_id, valid=DateRange(today, None))


def _norm(v) -> str | None:
    return None if v in (None, '') else str(v)


# Optional text and choice fields: an empty string clears them, as null does.
_CLEARABLE = ('nameNe', 'designation', 'grade', 'phone', 'email', 'ssfId', 'pfId', 'citId', 'bankCode', 'bankBranch', 'gender',
              'maritalStatus')


def clean_body(b: dict) -> dict:
    return {k: (None if k in _CLEARABLE and v == '' else v) for k, v in b.items()}


# Job and placement are changed through effective-dated career events (people.career), never by editing the record, so
# the history stays dated, the assignment keeps what did not change (its probation end too) and maker-checker applies.
# The exit date is set by recording an exit, so clearance runs first.
_PLACEMENT = (('designation', 'designation', 'Designation'), ('grade', 'grade', 'Grade'),
              ('employmentType', 'employment_type', 'Employment type'), ('branchId', 'branch_id', 'Branch'),
              ('orgUnitId', 'org_unit_id', 'Department'), ('managerId', 'manager_id', 'Manager'))


def _refuse_placement_and_exit(company_id: str, b: dict, before: dict) -> None:
    from hajiri.features.service import feature_on
    job = [label for k, col, label in _PLACEMENT if k in b and _norm(b[k]) != _norm(before[col])]
    if job:
        raise ConflictError(f"{', '.join(job)} {'is' if len(job) == 1 else 'are'} changed in the employee's career history, so the "
                            'change is dated and, with maker-checker on, gets a second HR approval: record a promotion, transfer '
                            'or designation, grade, manager or employment type change there')
    if 'exitDate' in b and _norm(b['exitDate']) != _norm(before['exit_date']):
        if b['exitDate'] is None:
            raise ConflictError('to undo an exit, cancel it under Exits (or cancel the scheduled separation in the career history); '
                                'someone who has left comes back with a rejoining in the career history')
        if feature_on(company_id, 'lifecycle'):
            raise ConflictError('the exit date is set by recording an exit under Exits, so clearance runs before the person leaves '
                                'and, with maker-checker on, a second HR approval is needed')
        raise ConflictError("the exit date is set by recording a separation in the employee's career history (with maker-checker "
                            'on, a second HR approval is needed)')


def update_employee(user: AuthUser, id_: str, body: dict) -> dict:
    """PATCH /employees/:id: only the fields sent, and of those only what changed, is written and goes to field history
    (a save that changes nothing writes nothing). Job, placement and exit date changes are refused with where to make
    them (_refuse_placement_and_exit); unchanged values sent back are fine."""
    from hajiri.people.history import diff_employee_rows, record_field_changes
    from hajiri.people.service import people_policy
    _require_hr(user)
    id_ = parse_uuid(str(id_))
    company_id = company_id_of(user)
    assert_not_self(user, id_, "another HR user must change your own employee record (use My profile to request a change)")
    b = clean_body(plain(validate(EmployeeIn, body, partial=True)))
    validate_refs(company_id, b, id_)
    before = _public(id_, company_id)
    if not before:
        raise NotFoundError('employee not found')
    _refuse_placement_and_exit(company_id, b, before)
    if people_policy(company_id)['makerChecker']:
        _maker_checked(b, before)
    join = _d(b['joinDate']) if b.get('joinDate') else (before['join_date'] if 'joinDate' not in b else None)
    if join and before['exit_date'] and before['exit_date'] < join:
        raise BadRequestError('join date cannot be after the exit date')
    probation_end = _d(b['probationEnd']) if b.get('probationEnd') else (before['probation_end'] if 'probationEnd' not in b else None)
    if join and probation_end and probation_end < join:
        raise BadRequestError('probation end cannot be before join date')
    if 'probationEnd' in b or 'joinDate' in b:
        # Only when either date changes, so a probation end recorded before the rule never blocks other edits.
        labour.check_probation_end(join, probation_end)
    with transaction.atomic():
        sets = {col: b[k] for k, col in _PATCH_MAP if k in b and k != 'exitDate' and _norm(b[k]) != _norm(before[col])}
        if b.get('pan'):
            assert_pan_free(company_id, b['pan'], id_)
        sets.update(_secrets(id_, b))
        today = npt_today()
        shift_changed = 'shiftId' in b and _norm(b['shiftId']) != _norm(before['shift_id'])
        if not sets and not shift_changed:
            return before
        if sets:
            Employee.objects.filter(pk=id_).update(**sets, updated_at=Now())
        if shift_changed:
            _move_shift(id_, b['shiftId'], today)
        after_row = _public(id_)
        changes = diff_employee_rows(before, after_row)
        if b.get('pan'):
            changes.append({'field': 'pan', 'label': 'PAN', 'from': 'Recorded' if before['has_pan'] else None, 'to': f"•••• {b['pan'][-4:]}"})
            changes = [x for x in changes if x['field'] != 'has_pan']
        record_field_changes(company_id=company_id, employee_id=id_, changes=changes, source='hr_edit', actor_id=user.id)
        audit('update', 'employee', actor_id=user.id, row_id=id_,
              after={'fields': sorted(k for k, v in b.items() if (k in ('pan', 'bankAccount') and v) or _changed(k, v, before))})
        if b.get('bankAccount') or any(_norm(b[k]) != _norm(before[col]) for k, col in (('bankCode', 'bank_code'), ('bankBranch', 'bank_branch'))
                                       if k in b):
            from hajiri.people.profile import notify_bank_change
            notify_bank_change(company_id, id_)
    return after_row


_COLUMN = {**dict(_PATCH_MAP), 'shiftId': 'shift_id'}


def _changed(key: str, value, before: dict) -> bool:
    col = _COLUMN.get(key)
    return col is not None and _norm(value) != _norm(before.get(col))


# Employee-form fields that need a second HR approval while people.policy.makerChecker is on: PAN and bank
# details, changed as profile requests instead. (Job, placement and exit date are refused for everyone above.)
_BANK_FIELDS = (('bankCode', 'bank_code'), ('bankBranch', 'bank_branch'))


def _maker_checked(b: dict, before: dict) -> None:
    if b.get('pan') or b.get('bankAccount') or any(k in b and _norm(b[k]) != _norm(before[col]) for k, col in _BANK_FIELDS):
        raise ConflictError("PAN and bank account changes need a second HR approval: edit them under the employee's profile (ID "
                            'documents, Bank account)')


def parse_csv(text: str) -> list[list[str]]:
    """RFC 4180 CSV (quotes, escaped quotes, CRLF) with the csv module; rows with nothing but blanks are dropped."""
    return [r for r in csv.reader(io.StringIO(text, newline='')) if any(f.strip() != '' for f in r)]


def _bool_text(v: str, *truthy: str) -> bool:
    return v.lower() in truthy


def import_csv(user: AuthUser, text: str | None, *, dry_run: bool = False) -> tuple[int, dict]:
    """Excel/CSV import with row-level validation. Returns (http status, body) as the TS route."""
    from hajiri.people.career import record_career_event
    _require_hr(user)
    if not text:
        raise BadRequestError('send CSV as text/csv body or {"csv": "..."}')
    data = parse_csv(text.lstrip('﻿') if text.startswith('﻿') else text)
    if len(data) < 2:
        raise BadRequestError('CSV needs a header row and at least one data row')
    if len(data) > 5001:
        raise BadRequestError('CSV has more than 5,000 data rows; split the file')
    header = [h.strip() for h in data[0]]
    for h in ('emp_code', 'name_en'):
        if h not in header:
            raise BadRequestError(f'missing column {h}')
    errors: list[dict] = []
    valid: list[dict] = []
    columns = {'nameNe': 'name_ne', 'gender': 'gender', 'dob': 'dob', 'maritalStatus': 'marital_status', 'joinDate': 'join_date',
               'designation': 'designation', 'grade': 'grade', 'phone': 'phone', 'email': 'email', 'regime': 'regime',
               'ssfId': 'ssf_id', 'pan': 'pan', 'bankCode': 'bank_code', 'bankBranch': 'bank_branch', 'bankAccount': 'bank_account'}
    for i in range(1, len(data)):
        rec = {h: (data[i][j].strip() if j < len(data[i]) else '') for j, h in enumerate(header)}
        cand = {'empCode': rec.get('emp_code', ''), 'nameEn': rec.get('name_en', ''),
                **{k: rec[col] for k, col in columns.items() if rec.get(col)}}
        if rec.get('ot_eligible'):
            cand['otEligible'] = rec['ot_eligible'].lower() == 'true' or rec['ot_eligible'] == '1'
        if rec.get('work_from_home'):
            cand['workFromHome'] = _bool_text(rec['work_from_home'], 'true', '1', 'yes')
        if 'emp_code' not in rec:
            del cand['empCode']
        try:
            valid.append(plain(validate(EmployeeIn, cand)))
        except ValidationError as res:
            for iss in res.issues:
                errors.append({'row': i + 1, 'message': f"{iss['path']}: {iss['message']}"})
    codes = [v['empCode'] for v in valid]
    for d in dict.fromkeys(cd for j, cd in enumerate(codes) if codes.index(cd) != j):
        errors.append({'row': 0, 'message': f'duplicate emp_code in file: {d}'})
    pans = [v['pan'] for v in valid if v.get('pan')]
    for d in dict.fromkeys(p for j, p in enumerate(pans) if pans.index(p) != j):
        errors.append({'row': 0, 'message': f'duplicate PAN in file: *****{d[-4:]}'})
    company_id = company_id_of(user)
    for v in valid:
        if not v.get('pan'):
            continue
        taken = pan_owner(company_id, v['pan'])
        if taken:
            errors.append({'row': 0, 'message': f"PAN of {v['empCode']} is already recorded for {taken}"})
    if errors or dry_run:
        return (400 if errors else 200), {'imported': 0, 'valid': len(valid), 'errors': errors}
    imported = 0
    from hajiri.workforce.work_week import defaults_for
    start = defaults_for(company_id)
    with transaction.atomic():
        for b in valid:
            try:
                with transaction.atomic():           # a savepoint: a duplicate code skips this row only
                    emp = Employee.objects.create(
                        company_id=company_id, emp_code=b['empCode'], name_en=b['nameEn'], name_ne=b.get('nameNe'), gender=b.get('gender'),
                        dob=b.get('dob'), marital_status=b.get('maritalStatus'), join_date=b.get('joinDate'),
                        designation=b.get('designation'), grade=b.get('grade'), phone=b.get('phone'), email=b.get('email'),
                        ot_eligible=b.get('otEligible', True), regime=b.get('regime', Employee.Regime.SSF), ssf_id=b.get('ssfId'),
                        bank_code=b.get('bankCode'), bank_branch=b.get('bankBranch'), work_from_home=b.get('workFromHome', False),
                        weekly_off_days=start['weeklyOffDays'])
            except IntegrityError as e:
                if getattr(getattr(e, '__cause__', None), 'sqlstate', None) != '23505':
                    raise
                errors.append({'row': 0, 'message': f"emp_code {b['empCode']} already exists; skipped"})
                continue
            id_ = str(emp.pk)
            secrets = _secrets(id_, b)
            if secrets:
                Employee.objects.filter(pk=id_).update(**secrets)
            frm = _d(b.get('joinDate')) or npt_today()
            EmployeeAssignment.objects.create(employee_id=id_, valid=DateRange(frm, None),
                                              employment_type=EmployeeAssignment.EmploymentType.REGULAR)
            if start['shiftId']:
                ShiftAssignment.objects.create(employee_id=id_, shift_id=start['shiftId'], valid=DateRange(frm, None))
            if b.get('designation'):
                link_designation(id_)
            details = {**({'designation': b['designation']} if b.get('designation') else {}), **({'grade': b['grade']} if b.get('grade') else {})}
            record_career_event(company_id=company_id, employee_id=id_, kind='hire', effective_date=frm, details=details, actor_id=user.id)
            imported += 1
        audit('import', 'employee', actor_id=user.id, after={'imported': imported, 'skipped': len(errors)})
    return 201, {'imported': imported, 'errors': errors}


def _range_text(r) -> str:
    """A daterange as PostgreSQL prints it: [2025-01-01,) or [2025-01-01,2026-01-01)."""
    lo = r.lower.isoformat() if r.lower else ''
    hi = r.upper.isoformat() if r.upper else ''
    return f"{'[' if r.lower_inc else '('}{lo},{hi}{']' if r.upper_inc else ')'}"


def assignments(user: AuthUser, id_: str) -> list[dict]:
    """Effective-dated assignment history."""
    id_ = parse_uuid(str(id_))
    assert_manages(user, id_)
    qs = (EmployeeAssignment.objects.for_company(company_id_of(user)).filter(employee_id=id_)
          .annotate(branch_name=F('branch__name_en'), manager_name=F('manager__name_en'), org_unit_name=F('org_unit__name_en'))
          .order_by('valid__startswith')
          .values('employee_id', 'valid', 'branch_id', 'org_unit_id', 'manager_id', 'employment_type', 'probation_end',
                  'branch_name', 'manager_name', 'org_unit_name'))
    out = []
    for r in qs:
        v = r.pop('valid')
        out.append({**r, 'valid': _range_text(v), 'valid_from': v.lower, 'valid_to': v.upper, 'employee_id': str(r['employee_id']),
                    'branch_id': r['branch_id'] and str(r['branch_id']), 'org_unit_id': r['org_unit_id'] and str(r['org_unit_id']),
                    'manager_id': r['manager_id'] and str(r['manager_id'])})
    return out


def audit_events(user: AuthUser, id_: str) -> list[dict]:
    """Employee-visible audit of their own record."""
    id_ = parse_uuid(str(id_))
    assert_manages(user, id_)
    actor = AppUser.objects.filter(pk=OuterRef('actor_id')).values('name')[:1]
    return list(AuditLog.objects.filter(row_id=id_).annotate(actor_name=Subquery(actor)).order_by('-id')
                .values('id', 'occurred_at', 'actor_id', 'action', 'table_name', 'row_id', 'actor_name')[:200])
