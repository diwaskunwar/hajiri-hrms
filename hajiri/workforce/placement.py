"""
Where and how a person works, in the industrial sense: the workforce fields of the dated employee assignment.

These are columns of employee_assignment, so they are dated with the rest of the job (branch, unit, manager) and a
change from a date splits the assignment there (people/career.py split_assignment). Every column is optional: an
assignment with none of them works exactly as before.

    cost_centre_id       the assignment's own cost centre; when empty, the unit's (or the nearest unit above it
                         with one) applies
    worker_category_id   the company-defined worker category (worker_category). A stable field: the leave, calendar
                         and payroll code read a person's category on a date from here (`placements`).
    engagement_type      'direct' (default), 'contract_labour' (supplied by a labour supplier) or 'direct_contract' (a
                         contract worker the company pays itself through contractor payments, not pay runs)
    contractor_id        the labour supplier; set exactly when engagement_type is 'contract_labour'

Every writer that opens a new assignment period from an old one copies `CARRIED` (`carried(row)`), so moving someone
to another unit does not silently drop their category, cost centre or supplier.

Public interface:
- CARRIED, carried(row) -> dict
- unit_cost_centres(company_id) -> {org_unit_id: cost_centre_id}
- placements(company_id, on, employee_ids=None) -> {employee_id: placement dict}
- last_locked_day(company_id) -> date | None
- placement(user, employee_id) / set_placement(user, employee_id, body)
"""
from __future__ import annotations

from datetime import date

from django.db import transaction
from django.db.models import Max

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, assert_not_self, company_id_of, has_role
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError, ForbiddenError, NotFoundError
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.db.models import Contractor, CostCentre, Employee, EmployeeAssignment, OrgUnit, PayrollPeriod, WorkerCategory

DIRECT = EmployeeAssignment.EngagementType.DIRECT
CONTRACT = EmployeeAssignment.EngagementType.CONTRACT_LABOUR
DIRECT_CONTRACT = EmployeeAssignment.EngagementType.DIRECT_CONTRACT

# The workforce columns of employee_assignment, copied into every period opened from an earlier one.
CARRIED: tuple[str, ...] = ('cost_centre_id', 'worker_category_id', 'engagement_type', 'contractor_id')
# The body keys of PUT /workforce/employees/{id}/placement and the column each one sets.
FIELDS: dict[str, str] = {'costCentreId': 'cost_centre_id', 'workerCategoryId': 'worker_category_id',
                          'engagementType': 'engagement_type', 'contractorId': 'contractor_id'}


def carried(row: dict | None) -> dict:
    """The workforce columns of an assignment row (a .values() dict), for the period that follows it."""
    return {k: row[k] for k in CARRIED if k in row} if row else {}


def unit_cost_centres(company_id) -> dict:
    """Each org unit's cost centre: its own, else the nearest unit above it that has one (None when no unit does)."""
    rows = {r['id']: r for r in OrgUnit.objects.for_company(company_id).values('id', 'parent_id', 'cost_centre_id')}
    out: dict = {}

    def walk(uid, depth=0):
        if uid in out:
            return out[uid]
        r = rows.get(uid)
        if r is None or depth > 50:
            return None
        cc = r['cost_centre_id'] or (walk(r['parent_id'], depth + 1) if r['parent_id'] else None)
        out[uid] = cc
        return cc

    for uid in rows:
        walk(uid)
    return out


def placements(company_id, on: date, employee_ids=None) -> dict[str, dict]:
    """
    The assignment in force on `on` for each employee of the company (or of `employee_ids`), with the effective cost
    centre: {employee_id: {'org_unit_id', 'branch_id', 'employment_type', 'cost_centre_id', 'cost_centre_source',
    'worker_category_id', 'engagement_type', 'contractor_id'}}, ids as strings. `cost_centre_source` is 'assignment',
    'unit' or None. People with no assignment that day are left out.
    """
    qs = EmployeeAssignment.objects.for_company(company_id).filter(valid__contains=on)
    if employee_ids is not None:
        qs = qs.filter(employee_id__in=list(employee_ids))
    units = unit_cost_centres(company_id)
    out: dict[str, dict] = {}
    for r in qs.values('employee_id', 'org_unit_id', 'branch_id', 'employment_type', *CARRIED):
        own = r['cost_centre_id']
        from_unit = units.get(r['org_unit_id']) if r['org_unit_id'] else None
        row = {k: (str(v) if v is not None and k.endswith('_id') else v) for k, v in r.items()}
        row['cost_centre_id'] = str(own or from_unit) if (own or from_unit) else None
        row['cost_centre_source'] = 'assignment' if own else ('unit' if from_unit else None)
        out[row.pop('employee_id')] = row
    return out


def last_locked_day(company_id) -> date | None:
    """The last day of the latest payroll period whose attendance is locked (None when none is)."""
    return (PayrollPeriod.objects.for_company(company_id).filter(attendance_locked_at__isnull=False)
            .aggregate(d=Max('end_ad'))['d'])


# ---------------------------------------------------------------- the placement of one person (HR)

def _hr(user: AuthUser) -> str:
    if not has_role(user, 'hr'):
        raise ForbiddenError('requires role hr')
    return company_id_of(user)


def _lookup(model, company_id, *cols) -> dict:
    return {str(r['id']): r for r in model.objects.for_company(company_id).values('id', *cols)}


def placement(user: AuthUser, employee_id: str) -> dict:
    """The person's workforce fields in force today and their history, one entry per assignment period."""
    company_id = _hr(user)
    eid = parse_uuid(employee_id)
    if not Employee.objects.for_company(company_id).filter(pk=eid).exists():
        raise NotFoundError('employee not found')
    centres = _lookup(CostCentre, company_id, 'code', 'name_en')
    categories = _lookup(WorkerCategory, company_id, 'code', 'name_en')
    suppliers = _lookup(Contractor, company_id, 'code', 'name', 'licence_valid_from', 'licence_valid_to')
    units = unit_cost_centres(company_id)
    periods = []
    for r in (EmployeeAssignment.objects.for_company(company_id).filter(employee_id=eid).order_by('valid__startswith')
              .values('valid', 'org_unit_id', 'org_unit__name_en', 'employment_type', *CARRIED)):
        cc = r['cost_centre_id'] or (units.get(r['org_unit_id']) if r['org_unit_id'] else None)
        sup = suppliers.get(str(r['contractor_id'])) if r['contractor_id'] else None
        periods.append({
            'validFrom': r['valid'].lower, 'validTo': r['valid'].upper,
            'orgUnitId': r['org_unit_id'] and str(r['org_unit_id']), 'orgUnitName': r['org_unit__name_en'],
            'employmentType': r['employment_type'],
            'costCentreId': r['cost_centre_id'] and str(r['cost_centre_id']),
            'effectiveCostCentre': _short(centres.get(str(cc)), 'name_en') if cc else None,
            'costCentreFromUnit': bool(cc and not r['cost_centre_id']),
            'workerCategoryId': r['worker_category_id'] and str(r['worker_category_id']),
            'workerCategory': _short(categories.get(str(r['worker_category_id'])), 'name_en') if r['worker_category_id'] else None,
            'engagementType': r['engagement_type'],
            'contractorId': r['contractor_id'] and str(r['contractor_id']),
            'contractor': _short(sup, 'name') if sup else None,
        })
    today = npt_today()
    current = next((p for p in periods if p['validFrom'] <= today and (p['validTo'] is None or p['validTo'] > today)), None)
    return {'current': current, 'periods': periods, 'lockedThrough': last_locked_day(company_id)}


def _short(row: dict | None, name: str) -> dict | None:
    return {'id': str(row['id']), 'code': row['code'], 'name': row[name]} if row else None


def _normalise(sets: dict) -> dict:
    """A supplier means contract labour and no supplier means direct, unless the body said which."""
    if 'contractor_id' in sets and 'engagement_type' not in sets:
        sets['engagement_type'] = CONTRACT if sets['contractor_id'] else DIRECT
    if sets.get('engagement_type') in (DIRECT, DIRECT_CONTRACT):
        sets['contractor_id'] = None
    if sets.get('engagement_type') == CONTRACT and not sets.get('contractor_id'):
        raise BadRequestError('contract labour needs its labour supplier (contractorId)')
    return sets


def validate_sets(company_id: str, sets: dict) -> None:
    """Refuse references outside the company (and inactive ones) before anything is written."""
    for col, model, label, active in (('cost_centre_id', CostCentre, 'cost centre', {'active': True}),
                                      ('worker_category_id', WorkerCategory, 'worker category', {'active': True}),
                                      ('contractor_id', Contractor, 'labour supplier',
                                       {'status': Contractor.Status.ACTIVE, 'kind': Contractor.Kind.LABOUR_SUPPLIER})):
        ref = sets.get(col)
        if ref and not model.objects.for_company(company_id).filter(pk=ref, **active).exists():
            raise BadRequestError(f'that {label} does not exist in your company or is inactive')


def _warnings(company_id: str, sets: dict, frm: date) -> list[str]:
    """Things HR should know but that do not stop the change (a supplier licence outside its validity)."""
    from .catalog import licence_state
    out = []
    if sets.get('contractor_id'):
        c = (Contractor.objects.for_company(company_id).filter(pk=sets['contractor_id'])
             .values('name', 'licence_valid_from', 'licence_valid_to').first())
        state = licence_state(c, frm) if c else 'unknown'
        if state in ('expired', 'not_yet'):
            out.append(f"{c['name']}'s licence is not valid on {frm.isoformat()} by the dates recorded for it")
        elif state == 'unknown':
            out.append(f"no licence validity is recorded for {c['name']}")
    return out


def set_placement(user: AuthUser, employee_id: str, body: dict) -> dict:
    """
    Change workforce fields from a date (HR): the assignment is split there and the period that starts on that day
    takes the new values; later planned periods keep theirs. Not for oneself, not on or before a day whose attendance
    payroll has locked (locked data is never rewritten), and not before the person joined.
    """
    from hajiri.people.career import split_assignment
    from .serializers import PlacementIn
    company_id = _hr(user)
    eid = parse_uuid(employee_id)
    emp = Employee.objects.for_company(company_id).filter(pk=eid).values('id', 'join_date').first()
    if not emp:
        raise NotFoundError('employee not found')
    assert_not_self(user, eid)
    b = plain(validate(PlacementIn, body))
    frm = date.fromisoformat(b.pop('from'))
    sets = {FIELDS[k]: v for k, v in b.items() if k in FIELDS}
    if not sets:
        raise BadRequestError('nothing to change')
    sets = _normalise(sets)
    locked = last_locked_day(company_id)
    if locked and frm <= locked:
        raise BadRequestError(f'payroll has locked attendance up to {locked.isoformat()}; choose a later date')
    if emp['join_date'] and frm < emp['join_date']:
        raise BadRequestError('the date is before the person joined')
    validate_sets(company_id, sets)
    with transaction.atomic():
        before = (EmployeeAssignment.objects.for_company(company_id).filter(employee_id=eid, valid__contains=frm)
                  .values(*CARRIED).first())
        split_assignment(str(eid), frm, sets)
        audit('workforce_placement', 'employee_assignment', actor_id=user.id, row_id=str(eid),
              before=plain(before) if before else None, after={'from': frm.isoformat(), **plain(sets)})
    return {**placement(user, str(eid)), 'warnings': _warnings(company_id, sets, frm)}
