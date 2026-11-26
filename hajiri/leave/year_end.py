"""
Leave year-end: carry-forward, the leave type's expiry and
the leave-year setting, applied by one idempotent, audited job that HR first runs as a dry run.

The leave year comes from `leave.policy.leaveYear`: 'fiscal' (default; 1 Shrawan to the end of Ashadh) or
'anniversary' (each employee's year runs from the BS date they joined; someone without a joining date follows the
fiscal year). Labour Act Sec 50 (the leave year) was not retrieved, so this stays a company setting (gap G-2).

At the end of an employee's leave year each balance type is closed with ledger rows (a double-entry ledger):

- a type that does not carry forward (`carry_forward` off) lapses: its positive balance expires on the last day;
- a type that carries forward moves the balance into the new year as a carry_forward pair (out on the last day, in on
  the first day of the next), at most `max_balance` (Sec 43: home leave 90, Sec 44: sick 45); the excess lapses and HR
  is told when the type is encashable (Sec 49(3)). With `expiry_days`, the carried days lapse that many days into the
  new year unless they are used first: leave taken in the new year uses carried days first.

Event leave (maternity, mourning: paid days per event, not a balance) and substitute leave (its own 21-day expiry,
Sec 42) are left alone. Each posting's note names the employee, type and year end, so applying twice posts nothing
the second time; leave dated in a closed year that is approved after the job ran stays in the ledger as posted.
"""
from __future__ import annotations

from datetime import date, timedelta

from django.db import transaction
from django.db.models import Exists, OuterRef, Q, Sum

from engines.bs_calendar import BsDate, ad_to_bs, bs_to_ad, days_in_bs_month, fiscal_year_of

from hajiri.core.audit import audit
from hajiri.core.settings_store import get_setting
from hajiri.core.users import user_ids_with_role
from hajiri.db.models import Employee, LeaveLedger, LeaveType
from hajiri.notifications.service import notify

from .service import Reason, dec, iso, num, round2

__all__ = ['leave_year_mode', 'year_end_of', 'preview_year_end', 'apply_year_end', 'expire_carried_leave']

SUBSTITUTE = 'SUBSTITUTE'


def leave_year_mode(company_id: str) -> str:
    """'fiscal' or 'anniversary' (leave.policy.leaveYear)."""
    policy = get_setting(company_id, 'leave.policy') or {}
    return 'anniversary' if isinstance(policy, dict) and policy.get('leaveYear') == 'anniversary' else 'fiscal'


def _bs_anniversary(join: BsDate, year: int) -> date:
    """The AD date of the join day's anniversary in a BS year (a day the month does not have becomes its last day)."""
    return date.fromisoformat(bs_to_ad(BsDate(year, join.month, min(join.day, days_in_bs_month(year, join.month)))))


def year_end_of(mode: str, join_date, as_of: date) -> date | None:
    """The last day of the most recent leave year that ended on or before `as_of`, or None when the employee's first
    leave year has not ended yet."""
    join = date.fromisoformat(iso(join_date)) if join_date else None
    if mode == 'anniversary' and join:
        jb, year = ad_to_bs(join), ad_to_bs(as_of).year
        start = _bs_anniversary(jb, year)
        if start > as_of:
            start = _bs_anniversary(jb, year - 1)
        end = start - timedelta(days=1)
    else:
        end = date.fromisoformat(fiscal_year_of(ad_to_bs(as_of)).start_ad) - timedelta(days=1)
    if join and end < join:
        return None
    return end


def _key(employee_id, type_id, end: date) -> str:
    return f'year_end:{employee_id}:{type_id}:{end.isoformat()}'


def _types(company_id: str) -> list[dict]:
    return list(LeaveType.objects.for_company(company_id).filter(event_days__isnull=True).exclude(code=SUBSTITUTE)
                .order_by('sort_order', 'code')
                .values('id', 'code', 'name_en', 'gender_scope', 'carry_forward', 'max_balance', 'expiry_days', 'encashable'))


def _plan_rows(company_id: str, as_of: date, employee_id: str | None = None) -> tuple[str, list[dict]]:
    mode = leave_year_mode(company_id)
    types = _types(company_id)
    emps = Employee.objects.for_company(company_id).filter(status=Employee.Status.ACTIVE)
    if employee_id:
        emps = emps.filter(pk=employee_id)
    emps = list(emps.order_by('emp_code', 'id').values('id', 'emp_code', 'name_en', 'gender', 'join_date'))
    if not types or not emps:
        return mode, []
    ends = {str(e['id']): year_end_of(mode, e['join_date'], as_of) for e in emps}
    done = {n.rsplit(':', 1)[0] if n.endswith((':out', ':in', ':cap')) else n
            for n in LeaveLedger.objects.filter(employee_id__in=list(ends), note__startswith='year_end:')
            .values_list('note', flat=True)}
    rows = []
    for e in emps:
        eid = str(e['id'])
        end = ends[eid]
        if end is None:
            continue
        # The balance on the last day, before this year end's own postings (so an applied row still shows).
        sums = dict(LeaveLedger.objects.filter(employee_id=eid, effective_date__lte=end)
                    .exclude(ref_type='year_end', effective_date=end).values('leave_type_id')
                    .annotate(b=Sum('delta_days')).order_by().values_list('leave_type_id', 'b'))
        for t in types:
            if t['gender_scope'] not in (LeaveType.GenderScope.ALL, e['gender']):
                continue
            balance = round2(num(sums.get(t['id'])))
            if balance <= 0:
                continue
            cap = None if t['max_balance'] is None else num(t['max_balance'])
            carried = 0.0
            if t['carry_forward']:
                carried = balance if cap is None else min(balance, cap)
            lapsed = round2(balance - carried)
            expires = (end + timedelta(days=1 + t['expiry_days'])) if t['carry_forward'] and t['expiry_days'] else None
            rows.append({'employeeId': eid, 'empCode': e['emp_code'], 'nameEn': e['name_en'], 'leaveTypeId': str(t['id']),
                         'code': t['code'], 'typeName': t['name_en'], 'yearEnd': end.isoformat(),
                         'balance': balance, 'carried': round2(carried), 'lapsed': lapsed,
                         'carriedExpiresOn': expires.isoformat() if expires else None,
                         'encashable': t['encashable'], 'overCap': bool(t['carry_forward'] and lapsed > 0),
                         'applied': _key(eid, t['id'], end) in done})
    return mode, rows


def _summary(mode: str, rows: list[dict]) -> dict:
    todo = [r for r in rows if not r['applied']]
    return {'mode': mode, 'employees': len({r['employeeId'] for r in todo}),
            'carriedDays': round2(sum(r['carried'] for r in todo)), 'lapsedDays': round2(sum(r['lapsed'] for r in todo)),
            'pending': len(todo), 'applied': len(rows) - len(todo)}


def preview_year_end(company_id: str, as_of: date) -> dict:
    """The dry run: what applying would post for each employee's most recent leave-year end on or before `as_of`, with
    the rows already applied marked. {'asOf', 'summary', 'rows'}."""
    mode, rows = _plan_rows(company_id, as_of)
    return {'asOf': as_of.isoformat(), 'summary': _summary(mode, rows), 'rows': rows}


def _post(row: dict, posted_by: str | None) -> int:
    end = date.fromisoformat(row['yearEnd'])
    key = _key(row['employeeId'], row['leaveTypeId'], end)
    common = {'employee_id': row['employeeId'], 'leave_type_id': row['leaveTypeId'], 'ref_type': 'year_end',
              'posted_by_id': posted_by}
    n = 0
    if row['carried'] > 0:
        LeaveLedger.objects.create(**common, effective_date=end, delta_days=dec(-row['carried']),
                                   reason=Reason.CARRY_FORWARD, note=f'{key}:out')
        LeaveLedger.objects.create(**common, effective_date=end + timedelta(days=1), delta_days=dec(row['carried']),
                                   reason=Reason.CARRY_FORWARD, note=f'{key}:in',
                                   expires_on=date.fromisoformat(row['carriedExpiresOn']) if row['carriedExpiresOn'] else None)
        n += 2
    if row['lapsed'] > 0:
        LeaveLedger.objects.create(**common, effective_date=end, delta_days=dec(-row['lapsed']), reason=Reason.EXPIRY,
                                   note=f'{key}:cap' if row['overCap'] else key)
        n += 1
    return n


def apply_year_end(company_id: str, as_of: date, *, actor_id: str | None = None, employee_id: str | None = None) -> dict:
    """Post what the dry run shows, once: {'asOf', 'summary', 'postings', 'rows'}. Each employee is closed under a lock
    on their row, after checking again that their year end was not applied in the meantime; one audit entry records
    the run. Carried leave whose expiry has passed lapses in the same run."""
    mode, rows = _plan_rows(company_id, as_of, employee_id)
    postings, done = 0, []
    by_emp: dict[str, list[dict]] = {}
    for r in rows:
        if not r['applied']:
            by_emp.setdefault(r['employeeId'], []).append(r)
    for eid, items in by_emp.items():
        with transaction.atomic():
            list(Employee.objects.select_for_update(no_key=True).filter(pk=eid).values_list('pk', flat=True))
            _, fresh = _plan_rows(company_id, as_of, eid)
            for r in fresh:
                if r['applied']:
                    continue
                postings += _post(r, actor_id)
                done.append(r)
    expired = expire_carried_leave(company_id, as_of)
    summary = _summary(mode, done)
    summary['expiredCarried'] = expired
    audit('year_end', 'leave_ledger', actor_id=actor_id, row_id=str(company_id),
          after={'asOf': as_of.isoformat(), 'mode': mode, 'postings': postings, 'employees': summary['employees'],
                 'carriedDays': summary['carriedDays'], 'lapsedDays': summary['lapsedDays'], 'expiredCarried': expired})
    for r in done:
        if r['overCap'] and r['encashable']:
            for user_id in user_ids_with_role(company_id, 'hr'):
                notify(company_id=company_id, user_id=user_id, employee_id=r['employeeId'], template='leave.cap_exceeded',
                       title='Leave balance above cap at year end',
                       body=f"{r['typeName']}: {r['lapsed']} day(s) above the cap lapsed at the year end of {r['empCode']}; "
                            'the excess should be paid out (Sec 49(3)).',
                       payload={'leaveTypeId': r['leaveTypeId'], 'excess': r['lapsed']})
    return {'asOf': as_of.isoformat(), 'summary': summary, 'postings': postings, 'rows': done}


def expire_carried_leave(company_id: str, as_of: date | str) -> int:
    """Carried-forward days not used by their expiry date lapse (`expiry_days`). Leave taken since the carry-in counts
    against the carried days first; the balance never goes below zero because of expiry. Returns rows expired."""
    as_of = date.fromisoformat(as_of) if isinstance(as_of, str) else as_of
    lapsed = LeaveLedger.objects.filter(reason=Reason.EXPIRY, ref_type='carry_forward', ref_id=OuterRef('pk'))
    due = (LeaveLedger.objects.filter(leave_type__company_id=company_id, reason=Reason.CARRY_FORWARD, delta_days__gt=0,
                                      expires_on__isnull=False, expires_on__lt=as_of)
           .exclude(Exists(lapsed)).values('id', 'employee_id', 'leave_type_id', 'delta_days', 'effective_date', 'expires_on'))
    n = 0
    for row in due:
        mine = LeaveLedger.objects.filter(employee_id=row['employee_id'], leave_type_id=row['leave_type_id'])
        used = -num(mine.filter(Q(reason__in=(Reason.USAGE, Reason.ENCASHMENT, Reason.CANCELLATION)),
                                effective_date__gte=row['effective_date'], effective_date__lte=row['expires_on'])
                    .aggregate(s=Sum('delta_days'))['s'])
        balance = num(mine.aggregate(s=Sum('delta_days'))['s'])
        lapse = round2(min(max(0.0, num(row['delta_days']) - max(0.0, used)), max(0.0, balance)))
        LeaveLedger.objects.create(employee_id=row['employee_id'], leave_type_id=row['leave_type_id'],
                                   effective_date=row['expires_on'], delta_days=dec(-lapse), reason=Reason.EXPIRY,
                                   ref_type='carry_forward', ref_id=row['id'],
                                   note=f"carried-forward leave expired after {iso(row['expires_on'])}")
        n += 1
    return n
