"""
Position management: the seats of the organisation, whether or not someone sits in them, and the headcount plan.

* A position has a code, a title, a job title (designation), a department, branch and cost centre, the position it
  reports to, an FTE, a monthly budget and a status: active, frozen (kept, not to be filled now) or closed (no longer
  needed). One person holds at most one position.
* Vacant = active with no holder, or a holder who has left. Leavers are not cleared automatically, so HR can see who
  left a seat empty; "Clear" empties it.
* "Make positions from current staff" gives every active person without a position one, from their current job title,
  department, branch and cost centre, reporting to their manager's position.
* The headcount plan sets, per department and Nepali fiscal year, how many people and what monthly cost are planned.
  The plan view compares it with the positions (filled, vacant, frozen), their budget and the holders' current monthly
  pay (the salary in force today: the sum of its base amounts; wage-rate staff are not counted in pay).
* Hiring: a hiring request can name the vacant position it fills; with the company setting "hiring needs a vacant
  position" (positions.requireForHiring) every request must. When the hired person joins, they take the position.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.db.models import Count, F, Q

from engines.bs_calendar import ad_to_bs, fiscal_year_of
from hajiri.core.audit import audit
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError, ConflictError, NotFoundError
from hajiri.core.settings_store import get_setting, put_setting
from hajiri.db.models import (
    Branch, CostCentre, Designation, Employee, EmployeeAssignment, HeadcountPlan, HiringRequisition, OrgUnit, Position,
    SalaryAssignment,
)

REQUIRE_KEY = 'positions.requireForHiring'
OPEN_REQUESTS = (HiringRequisition.Status.PENDING, HiringRequisition.Status.APPROVED)

FIELDS = ('id', 'code', 'title', 'designation_id', 'org_unit_id', 'branch_id', 'cost_centre_id', 'reports_to_id', 'fte',
          'budget_monthly', 'status', 'holder_id', 'filled_since', 'note', 'created_at')


def _s(v):
    return None if v is None else str(v)


def _money(v) -> str | None:
    return None if v is None else f'{Decimal(v):.2f}'


def current_fiscal_year(today: date | None = None) -> int:
    return fiscal_year_of(ad_to_bs(today or npt_today())).start_year


# ---------------------------------------------------------------- reading

def _pay(company_id: str, employee_ids, on: date) -> dict[str, Decimal]:
    """Monthly pay in force on `on` per employee: the sum of the salary's base amounts (monthly salaries only)."""
    ids = [i for i in employee_ids if i]
    if not ids:
        return {}
    out: dict[str, Decimal] = {}
    for a in SalaryAssignment.objects.for_company(company_id).filter(employee_id__in=ids, valid__contains=on).values(
            'employee_id', 'base_amounts', 'wage_basis'):
        if (a['wage_basis'] or 'monthly') != 'monthly':
            continue
        out[str(a['employee_id'])] = sum((Decimal(str(v)) for v in (a['base_amounts'] or {}).values() if v not in (None, '')),
                                         Decimal(0))
    return out


def _row(p: dict, pay: dict[str, Decimal]) -> dict:
    left = bool(p['holder_id']) and p['holder_status'] == Employee.Status.EXITED
    holder = ({'id': _s(p['holder_id']), 'name': p['holder_name'], 'code': p['holder_code'], 'left': left}
              if p['holder_id'] else None)
    return {
        'id': _s(p['id']), 'code': p['code'], 'title': p['title'],
        'designationId': _s(p['designation_id']), 'designation': p['designation_name'],
        'orgUnitId': _s(p['org_unit_id']), 'department': p['department'],
        'branchId': _s(p['branch_id']), 'branch': p['branch_name'],
        'costCentreId': _s(p['cost_centre_id']), 'costCentre': p['cost_centre_name'],
        'reportsToId': _s(p['reports_to_id']),
        'reportsTo': f"{p['reports_to_code']} {p['reports_to_title']}" if p['reports_to_id'] else None,
        'fte': f"{Decimal(p['fte']):.2f}", 'budgetMonthly': _money(p['budget_monthly']), 'status': p['status'],
        'holder': holder, 'filledSince': p['filled_since'].isoformat() if p['filled_since'] else None,
        'vacant': p['status'] == Position.Status.ACTIVE and (not p['holder_id'] or left),
        'pay': _money(pay.get(str(p['holder_id']))) if p['holder_id'] and not left else None,
        'note': p['note'], 'openRequests': p['open_requests'],
    }


def _query(company_id: str):
    return (Position.objects.for_company(company_id)
            .annotate(open_requests=Count('requisitions', filter=Q(requisitions__status__in=OPEN_REQUESTS)))
            .values(*FIELDS, 'open_requests', designation_name=F('designation__name_en'), department=F('org_unit__name_en'),
                    branch_name=F('branch__name_en'), cost_centre_name=F('cost_centre__name_en'),
                    reports_to_code=F('reports_to__code'), reports_to_title=F('reports_to__title'),
                    holder_name=F('holder__name_en'), holder_code=F('holder__emp_code'), holder_status=F('holder__status')))


def _rows(company_id: str) -> list[dict]:
    rows = list(_query(company_id).order_by('code'))
    pay = _pay(company_id, [r['holder_id'] for r in rows], npt_today())
    return [_row(r, pay) for r in rows]


def list_positions(company_id: str) -> dict:
    out = _rows(company_id)
    held = {r['holder']['id'] for r in out if r['holder'] and not r['holder']['left']}
    unplaced = Employee.objects.for_company(company_id).filter(status=Employee.Status.ACTIVE).exclude(pk__in=held).count()
    return {'positions': out, 'withoutPosition': unplaced, 'requireForHiring': bool(get_setting(company_id, REQUIRE_KEY, False)),
            'summary': {'total': len(out), 'filled': sum(1 for r in out if r['holder'] and not r['holder']['left']),
                        'vacant': sum(1 for r in out if r['vacant']),
                        'frozen': sum(1 for r in out if r['status'] == Position.Status.FROZEN),
                        'closed': sum(1 for r in out if r['status'] == Position.Status.CLOSED)}}


def get_position(company_id: str, position_id: str) -> dict:
    r = _query(company_id).filter(pk=position_id).first()
    if not r:
        raise NotFoundError('position not found')
    return _row(r, _pay(company_id, [r['holder_id']], npt_today()))


def vacant_positions(company_id: str) -> list[dict]:
    """For the hiring request form: active positions with nobody (still working) in them and no request running."""
    return [r for r in _rows(company_id) if r['vacant'] and not r['openRequests']]


# ---------------------------------------------------------------- writing

def _next_number(company_id: str) -> int:
    n = 0
    for code in Position.objects.for_company(company_id).filter(code__regex=r'^P-[0-9]+$').values_list('code', flat=True):
        n = max(n, int(code[2:]))
    return n + 1


def _check_ref(model, company_id: str, value, label: str) -> None:
    if value and not model.objects.for_company(company_id).filter(pk=value).exists():
        raise BadRequestError(f'that {label} is not in this company')


def _check_chain(company_id: str, position_id: str | None, reports_to: str | None) -> None:
    """The position it reports to must exist here, and following "reports to" upwards must never come back to it."""
    if not reports_to:
        return
    parents = {str(k): _s(v) for k, v in Position.objects.for_company(company_id).values_list('id', 'reports_to_id')}
    if reports_to not in parents:
        raise BadRequestError('the position it reports to is not in this company')
    seen, cur = set(), reports_to
    while cur:
        if cur == position_id:
            raise BadRequestError('a position cannot report to itself or to one of the positions below it')
        if cur in seen:
            break
        seen.add(cur)
        cur = parents.get(cur)


def save_position(company_id: str, b: dict, actor_id: str, position_id: str | None = None) -> dict:
    for model, key, label in ((Designation, 'designationId', 'job title'), (OrgUnit, 'orgUnitId', 'department'),
                              (Branch, 'branchId', 'branch'), (CostCentre, 'costCentreId', 'cost centre')):
        _check_ref(model, company_id, b.get(key), label)
    _check_chain(company_id, position_id, _s(b.get('reportsToId')))
    fields = {'title': b['title'].strip(), 'designation_id': b.get('designationId'), 'org_unit_id': b.get('orgUnitId'),
              'branch_id': b.get('branchId'), 'cost_centre_id': b.get('costCentreId'), 'reports_to_id': b.get('reportsToId'),
              'fte': b.get('fte') or Decimal(1), 'budget_monthly': b.get('budgetMonthly'),
              'note': (b.get('note') or '').strip() or None}
    if b.get('status'):
        fields['status'] = b['status']
    with transaction.atomic():
        try:
            if position_id:
                cur = Position.objects.for_company(company_id).select_for_update().filter(pk=position_id).first()
                if not cur:
                    raise NotFoundError('position not found')
                if fields.get('status') in (Position.Status.CLOSED, Position.Status.FROZEN) and cur.holder_id and \
                        Employee.objects.for_company(company_id).filter(pk=cur.holder_id, status=Employee.Status.ACTIVE).exists():
                    raise ConflictError('someone holds this position: move them or clear it first')
                if fields.get('status') == Position.Status.CLOSED:
                    fields['holder_id'], fields['filled_since'] = None, None
                if (b.get('code') or '').strip():
                    fields['code'] = b['code'].strip()
                Position.objects.for_company(company_id).filter(pk=position_id).update(**fields)
                pid = position_id
            else:
                if fields.get('status') == Position.Status.CLOSED:
                    raise BadRequestError('a new position cannot start closed')
                code = (b.get('code') or '').strip() or f'P-{_next_number(company_id):04d}'
                pid = str(Position.objects.create(company_id=company_id, code=code, created_by_id=actor_id, **fields).pk)
        except IntegrityError as e:
            if 'position_company_id_code_key' in str(e):
                raise ConflictError('another position already has that code') from e
            raise
        audit('update' if position_id else 'create', 'position', actor_id=actor_id, row_id=pid,
              after={k: _s(v) for k, v in fields.items()})
    return get_position(company_id, pid)


def set_holder(company_id: str, position_id: str, employee_id: str | None, since: str | None, actor_id: str, *,
               move: bool = False) -> dict:
    """Put someone in a position (or empty it with employee_id None). With `move`, they leave the position they held."""
    with transaction.atomic():
        p = Position.objects.for_company(company_id).select_for_update().filter(pk=position_id).first()
        if not p:
            raise NotFoundError('position not found')
        if employee_id:
            employee_id = str(employee_id)
            if p.status != Position.Status.ACTIVE:
                raise ConflictError(f'this position is {p.status}: make it active before filling it')
            e = Employee.objects.for_company(company_id).filter(pk=employee_id).values('status', 'name_en').first()
            if not e or e['status'] != Employee.Status.ACTIVE:
                raise BadRequestError('choose someone who works here now')
            other = Position.objects.for_company(company_id).filter(holder_id=employee_id).exclude(pk=position_id).first()
            if other:
                if not move:
                    raise ConflictError(f"{e['name_en']} already holds {other.code} {other.title}. Move them to this one instead?")
                Position.objects.for_company(company_id).filter(pk=other.pk).update(holder_id=None, filled_since=None)
            Position.objects.for_company(company_id).filter(pk=p.pk).update(holder_id=employee_id,
                                                    filled_since=date.fromisoformat(since) if since else npt_today())
        else:
            Position.objects.for_company(company_id).filter(pk=p.pk).update(holder_id=None, filled_since=None)
        audit('update', 'position', actor_id=actor_id, row_id=position_id, before={'holder': _s(p.holder_id)},
              after={'holder': employee_id, 'moved': bool(move)})
    return get_position(company_id, position_id)


def delete_position(company_id: str, position_id: str, actor_id: str) -> None:
    """Only a position made by mistake goes: nobody in it, nothing reporting to it, no hiring request. Else close it."""
    with transaction.atomic():
        p = Position.objects.for_company(company_id).select_for_update().filter(pk=position_id).first()
        if not p:
            raise NotFoundError('position not found')
        if (p.holder_id or Position.objects.for_company(company_id).filter(reports_to_id=p.pk).exists()
                or HiringRequisition.objects.for_company(company_id).filter(position_id=p.pk).exists()):
            raise ConflictError('this position is in use (someone holds it, others report to it or hiring used it): close it instead')
        Position.objects.for_company(company_id).filter(pk=p.pk).delete()
        audit('delete', 'position', actor_id=actor_id, row_id=position_id, before={'code': p.code, 'title': p.title})


def make_from_staff(company_id: str, actor_id: str) -> dict:
    """One position per active person who has none, from their current job; then each reports to their manager's."""
    today = npt_today()
    held = set(Position.objects.for_company(company_id).exclude(holder_id=None).values_list('holder_id', flat=True))
    people = list(Employee.objects.for_company(company_id).filter(status=Employee.Status.ACTIVE).exclude(pk__in=held)
                  .order_by('emp_code').values('id', 'designation', 'designation_ref_id', 'join_date'))
    if not people:
        return {'made': 0, 'linked': 0}
    current = {r['employee_id']: r for r in EmployeeAssignment.objects.for_company(company_id).filter(valid__contains=today)
               .values('employee_id', 'org_unit_id', 'branch_id', 'cost_centre_id', 'manager_id')}
    titles = dict(Designation.objects.for_company(company_id).values_list('id', 'name_en'))
    n = _next_number(company_id)
    with transaction.atomic():
        for p in people:
            a = current.get(p['id'], {})
            title = ((titles.get(p['designation_ref_id']) or p['designation'] or '').strip() or 'Position')[:120]
            Position.objects.create(company_id=company_id, code=f'P-{n:04d}', title=title, designation_id=p['designation_ref_id'],
                                    org_unit_id=a.get('org_unit_id'), branch_id=a.get('branch_id'),
                                    cost_centre_id=a.get('cost_centre_id'), holder_id=p['id'],
                                    filled_since=p['join_date'] or today, created_by_id=actor_id)
            n += 1
        # Reporting lines: each new position reports to the position its holder's manager holds (when there is one).
        by_holder = dict(Position.objects.for_company(company_id).exclude(holder_id=None).values_list('holder_id', 'id'))
        linked = 0
        for p in people:
            mgr = current.get(p['id'], {}).get('manager_id')
            mine = by_holder.get(p['id'])
            if mgr and mgr in by_holder and mine and by_holder[mgr] != mine:
                linked += Position.objects.for_company(company_id).filter(pk=mine, reports_to_id=None).update(reports_to_id=by_holder[mgr])
        audit('create', 'position', actor_id=actor_id, row_id=None, after={'fromStaff': len(people), 'linked': linked})
    return {'made': len(people), 'linked': linked}


def set_require_for_hiring(company_id: str, on: bool, actor_id: str) -> None:
    put_setting(company_id, REQUIRE_KEY, bool(on), updated_by=actor_id)
    audit('update', 'company_setting', actor_id=actor_id, row_id=None, after={REQUIRE_KEY: bool(on)})


# ---------------------------------------------------------------- headcount plan

def plan(company_id: str, fiscal_year: int | None = None) -> dict:
    fy = fiscal_year or current_fiscal_year()
    units = list(OrgUnit.objects.for_company(company_id).order_by('name_en').values('id', 'name_en'))
    plans = {p['org_unit_id']: p for p in HeadcountPlan.objects.for_company(company_id).filter(fiscal_year=fy).values(
        'org_unit_id', 'planned_headcount', 'planned_monthly_cost', 'note')}
    positions = _rows(company_id)
    people: dict = {}
    for a in (EmployeeAssignment.objects.for_company(company_id).filter(employee__status=Employee.Status.ACTIVE,
                                                                        valid__contains=npt_today()).values('org_unit_id')):
        people[a['org_unit_id']] = people.get(a['org_unit_id'], 0) + 1

    def line(unit_id, name):
        mine = [p for p in positions if p['orgUnitId'] == _s(unit_id)]
        active = [p for p in mine if p['status'] == Position.Status.ACTIVE]
        pl = plans.get(unit_id) or {}
        planned = pl.get('planned_headcount')
        return {'orgUnitId': _s(unit_id), 'department': name, 'planned': planned,
                'plannedCost': _money(pl.get('planned_monthly_cost')), 'note': pl.get('note'),
                'positions': len(active), 'filled': sum(1 for p in active if p['holder'] and not p['holder']['left']),
                'vacant': sum(1 for p in active if p['vacant']),
                'frozen': sum(1 for p in mine if p['status'] == Position.Status.FROZEN),
                'people': people.get(unit_id, 0),
                'budget': _money(sum((Decimal(p['budgetMonthly']) for p in active if p['budgetMonthly']), Decimal(0))),
                'pay': _money(sum((Decimal(p['pay']) for p in active if p['pay']), Decimal(0))),
                'overPlan': planned is not None and len(active) > planned}

    lines = [line(u['id'], u['name_en']) for u in units]
    if any(p['orgUnitId'] is None for p in positions) or people.get(None):
        lines.append(line(None, 'No department'))
    total = {k: sum(x[k] for x in lines) for k in ('positions', 'filled', 'vacant', 'frozen', 'people')}
    planned = [x['planned'] for x in lines if x['planned'] is not None]
    total['planned'] = sum(planned) if planned else None
    for k in ('budget', 'pay', 'plannedCost'):
        total[k] = _money(sum((Decimal(x[k]) for x in lines if x[k]), Decimal(0)))
    return {'fiscalYear': fy, 'label': f'{fy}/{str(fy + 1)[-2:]}', 'lines': lines, 'total': total}


def save_plan(company_id: str, b: dict, actor_id: str) -> dict:
    _check_ref(OrgUnit, company_id, b['orgUnitId'], 'department')
    with transaction.atomic():
        HeadcountPlan.objects.for_company(company_id).update_or_create(
            company_id=company_id, org_unit_id=b['orgUnitId'], fiscal_year=b['fiscalYear'],
            defaults={'planned_headcount': b['plannedHeadcount'], 'planned_monthly_cost': b.get('plannedMonthlyCost'),
                      'note': (b.get('note') or '').strip() or None, 'updated_by_id': actor_id})
        audit('update', 'headcount_plan', actor_id=actor_id, row_id=None,
              after={'orgUnit': str(b['orgUnitId']), 'fiscalYear': b['fiscalYear'], 'headcount': b['plannedHeadcount']})
    return plan(company_id, b['fiscalYear'])


# ---------------------------------------------------------------- hiring

def check_for_requisition(company_id: str, position_id) -> dict | None:
    """For a new hiring request: the position must be active, vacant and not already being hired for. With the
    company rule on, a position is required. Returns the position, to fill the request in from."""
    if not position_id:
        if get_setting(company_id, REQUIRE_KEY, False):
            raise BadRequestError('choose the vacant position this request fills (your company requires one for hiring)')
        return None
    p = get_position(company_id, str(position_id))
    if p['status'] != Position.Status.ACTIVE:
        raise BadRequestError(f"position {p['code']} is {p['status']}: only an active position can be hired for")
    if not p['vacant']:
        raise ConflictError(f"position {p['code']} is held by {p['holder']['name']}")
    if p['openRequests']:
        raise ConflictError(f"position {p['code']} already has a hiring request in progress")
    return p


def on_hired(event) -> None:
    """Hire hook: the new person takes the vacant position their hiring request was for."""
    from hajiri.db.models import HiringJob
    req_id = HiringJob.objects.for_company(event.company_id).filter(pk=event.job_id).values_list('requisition_id', flat=True).first()
    if not req_id:
        return
    pos_id = (HiringRequisition.objects.for_company(event.company_id).filter(pk=req_id)
              .values_list('position_id', flat=True).first())
    if not pos_id:
        return
    p = Position.objects.for_company(event.company_id).filter(pk=pos_id, status=Position.Status.ACTIVE).first()
    if not p:
        return
    if p.holder_id and Employee.objects.for_company(event.company_id).filter(pk=p.holder_id, status=Employee.Status.ACTIVE).exists():
        return                                               # someone was put in it meanwhile: leave it to HR
    if Position.objects.for_company(event.company_id).filter(holder_id=event.employee_id).exists():
        return
    Position.objects.for_company(event.company_id).filter(pk=p.pk).update(
        holder_id=event.employee_id, filled_since=date.fromisoformat(event.join_date))
    audit('update', 'position', actor_id=event.actor_id, row_id=str(p.pk), after={'holder': event.employee_id, 'byHire': True})
