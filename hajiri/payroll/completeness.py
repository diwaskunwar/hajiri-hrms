"""
No pay without a schedule or an attendance record.

- **Unscheduled days.** A working day of an employed person that nothing schedules (no shift assignment, roster row or
  approved shift change) is `Unscheduled`. How such days are paid is the company's decision
  (`payroll.policy.unscheduledDays`): `undecided`, the default for every company until HR chooses, stops pre-flight
  while there are any (HR may calculate anyway with an audited reason, which pays them as before); `paid` pays them as
  worked (the behaviour before this change); `unpaid` deducts them as unpaid days.
- **Completeness.** Every day of a salaried person's employment inside the days a run pays, up to today, should have
  an attendance record; a day without one would be paid as worked. Days with no shift calculated before the
  Unscheduled status existed are still `OffShift` without a roster row: they are recalculated too, which tells a day
  off from an unscheduled day. "Lock attendance" and "Calculate missing days" recalculate both first.
- **Days after today** cannot be checked; they are paid as worked, and pre-flight says so.
- **The no-shift report** lists salaried people with days that nothing schedules, so HR fixes rosters before the run.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

from django.db.backends.postgresql.psycopg_any import DateRange

from engines.bs_calendar import bs_month_bounds

from hajiri.core.clock import npt_today
from hajiri.db.models import (AttendanceDay, Employee, PayrollPeriod, RegularisationRequest, Roster, SalaryAssignment,
                              ShiftAssignment)

from .numbers import iso
from .queries import department_on, latest_days

log = logging.getLogger('hajiri.payroll')

Day = AttendanceDay.Status
Reg = RegularisationRequest

POLICIES = ('undecided', 'paid', 'unpaid')
# Days recalculated at once by "Lock attendance" or "Calculate missing days"; more go to the background worker.
INLINE_MAX = 200


def today() -> str:
    return npt_today().isoformat()


def _each(lo: str, hi: str):
    d, end = date.fromisoformat(lo), date.fromisoformat(hi)
    while d <= end:
        yield d.isoformat()
        d += timedelta(days=1)


def plural(n: int, word: str = 'day') -> str:
    return f"{n} {word if n == 1 else word + 's'}"


def employment_windows(emps: list[dict], start: str, end: str, until: str | None = None) -> dict[str, tuple[str, str]]:
    """Each employee's days inside [start, end] (ISO), clipped to their employment and to `until`; employees with no
    day left are left out."""
    out: dict[str, tuple[str, str]] = {}
    for e in emps:
        lo = max(e['join_date'], start) if e['join_date'] else start
        hi = min(e['exit_date'], end) if e['exit_date'] else end
        if until is not None:
            hi = min(hi, until)
        if lo <= hi:
            out[str(e['id'])] = (lo, hi)
    return out


def future_days(emps: list[dict], start: str, end: str, until: str) -> int:
    """Employed days after `until` inside [start, end], summed over the employees."""
    n = 0
    for lo, hi in employment_windows(emps, start, end).values():
        first = max(lo, (date.fromisoformat(until) + timedelta(days=1)).isoformat())
        if first <= hi:
            n += (date.fromisoformat(hi) - date.fromisoformat(first)).days + 1
    return n


def day_issues(windows: dict[str, tuple[str, str]]) -> dict[str, dict[str, list[str]]]:
    """Per employee with something to look at, the dates inside their window that are 'unscheduled' (status
    Unscheduled), 'missing' (no attendance record) or 'stale' (an unlocked OffShift day with no roster row or approved
    shift change: calculated before the Unscheduled status, so recalculating it tells whether it is a day off)."""
    if not windows:
        return {}
    ids = list(windows)
    lo, hi = min(w[0] for w in windows.values()), max(w[1] for w in windows.values())
    have: dict[tuple[str, str], tuple[str, bool]] = {}
    for e, d, status, locked in (latest_days().filter(employee_id__in=ids, local_date__range=(lo, hi))
                                 .values_list('employee_id', 'local_date', 'status', 'locked_at')):
        have[(str(e), d.isoformat())] = (status, locked is not None)
    off = {e for (e, _), (status, locked) in have.items() if status == Day.OFF_SHIFT and not locked}
    explained: set[tuple[str, str]] = set()
    if off:
        explained = {(str(e), d.isoformat()) for e, d in
                     Roster.objects.filter(employee_id__in=off, local_date__range=(lo, hi)).values_list('employee_id', 'local_date')}
        explained |= {(str(e), d.isoformat()) for e, d in
                      Reg.objects.filter(employee_id__in=off, local_date__range=(lo, hi), kind=Reg.Kind.SHIFT_CHANGE,
                                         status=Reg.Status.APPROVED).values_list('employee_id', 'local_date')}
    out: dict[str, dict[str, list[str]]] = {}
    for eid, (a, b) in windows.items():
        found: dict[str, list[str]] = {'unscheduled': [], 'missing': [], 'stale': []}
        for d in _each(a, b):
            row = have.get((eid, d))
            if row is None:
                found['missing'].append(d)
            elif row[0] == Day.UNSCHEDULED:
                found['unscheduled'].append(d)
            elif row[0] == Day.OFF_SHIFT and not row[1] and (eid, d) not in explained:
                found['stale'].append(d)
        if any(found.values()):
            out[eid] = found
    return out


def schedule_checks(emps: list[dict], p: dict, policy: str, period_locked: bool, blockers: list[dict],
                    warnings: list[dict], report_link: str) -> None:
    """Pre-flight for the employees whose salary days a run pays: unscheduled days by the company's decision, days
    without an up-to-date attendance record, and days after today."""
    now = today()
    issues = day_issues(employment_windows(emps, p['start_ad'], p['end_ad'], until=now))
    codes = {str(e['id']): e['emp_code'] for e in emps}

    def listing(keys: tuple[str, ...]) -> tuple[int, list[str]]:
        rows = sorted((codes[e], sum(len(v[k]) for k in keys)) for e, v in issues.items())
        rows = [(c, n) for c, n in rows if n]
        return sum(n for _, n in rows), [f'{c}: {plural(n)}' for c, n in rows]

    total, employees = listing(('unscheduled',))
    if total:
        found = {'code': 'unscheduled_days', 'count': total, 'employees': employees, 'to': report_link}
        if policy == 'paid':
            warnings.append({**found, 'message': 'Working days with no shift, roster or shift assignment are paid as worked '
                                                 '(Settings > Payroll)'})
        elif policy == 'unpaid':
            warnings.append({**found, 'message': 'Working days with no shift, roster or shift assignment are not paid: they '
                                                 'are deducted as unpaid days (Settings > Payroll)'})
        else:
            blockers.append({**found, 'message': 'Working days with no shift, roster or shift assignment. Assign shifts, or '
                                                 'decide in Settings > Payroll whether such days are paid'})
    total, employees = listing(('missing', 'stale'))
    if total:
        if period_locked:
            message = ('Days without an attendance record in a period whose attendance is locked. They cannot be '
                       'calculated any more; calculating anyway with a reason pays them as worked')
        else:
            message = ('Days without an up-to-date attendance record (never calculated, or calculated before days with '
                       'no shift were told apart). Calculate missing days, or lock attendance, which calculates them first')
        blockers.append({'code': 'attendance_days_missing', 'count': total, 'employees': employees, 'message': message,
                         'fixable': not period_locked})
    later = future_days(emps, p['start_ad'], p['end_ad'], now)
    if later:
        warnings.append({'code': 'future_days', 'count': later,
                         'message': 'Days after today are paid as worked; their attendance cannot be checked yet'})


def refresh_days(windows: dict[str, tuple[str, str]], reason: str) -> dict:
    """Recalculate the missing and stale days of `windows`: at once when there are at most INLINE_MAX of them, else
    queued for the background worker. A day that fails is logged and left as it was (pre-flight still lists it)."""
    from hajiri.attendance.service import enqueue_recompute, recompute_day
    issues = day_issues(windows)
    pairs = [(e, d) for e, v in issues.items() for d in v['missing'] + v['stale']]
    if len(pairs) > INLINE_MAX:
        enqueue_recompute(pairs, reason)
        return {'recalculated': 0, 'queued': len(pairs), 'failed': 0}
    done = failed = 0
    for e, d in pairs:
        try:
            recompute_day(e, d)
            done += 1
        except Exception:  # noqa: BLE001 - one bad day must not stop the others; pre-flight keeps listing it
            log.warning('could not calculate attendance for employee=%s date=%s', e, d, exc_info=True)
            failed += 1
    return {'recalculated': done, 'queued': 0, 'failed': failed}


# ---------------------------------------------------------------- the no-shift report

REPORT_COLUMNS = [
    {'key': 'empCode', 'header': 'Employee code'}, {'key': 'name', 'header': 'Name'}, {'key': 'department', 'header': 'Department'},
    {'key': 'currentShift', 'header': 'Shift assignment'}, {'key': 'daysEmployed', 'header': 'Days employed'},
    {'key': 'daysWithoutShift', 'header': 'Days with no shift'}, {'key': 'firstDayWithoutShift', 'header': 'First day with no shift'},
    {'key': 'unscheduledDays', 'header': 'Unscheduled days in attendance'}, {'key': 'missingDays', 'header': 'Days not calculated'},
]


def no_shift_report(company_id: str, bs_year: int, bs_month: int) -> dict:
    """Employees with a salary for the month and days that nothing schedules (no shift assignment, roster row or
    approved shift change), worked out from the schedule itself, with what attendance shows for the same days."""
    b = bs_month_bounds(bs_year, bs_month)
    start, end = b['startAd'], b['endAd']
    span = DateRange(date.fromisoformat(start), date.fromisoformat(end), '[]')
    salaried = SalaryAssignment.objects.filter(valid__overlap=span).values('employee_id')
    emps = list(Employee.objects.for_company(company_id)
                .filter(pk__in=salaried).exclude(join_date__gt=end).exclude(exit_date__lt=start)
                .annotate(department=department_on(start)).order_by('emp_code')
                .values('id', 'emp_code', 'name_en', 'department', 'join_date', 'exit_date'))
    for e in emps:
        e['id'], e['join_date'], e['exit_date'] = str(e['id']), iso(e['join_date']), iso(e['exit_date'])
    windows = employment_windows(emps, start, end)
    ids = list(windows)
    assigned: dict[str, list] = {}
    for e, rng, code in (ShiftAssignment.objects.filter(employee_id__in=ids, valid__overlap=span)
                         .values_list('employee_id', 'valid', 'shift__code')):
        assigned.setdefault(str(e), []).append((rng, code))
    rostered = {(str(e), d.isoformat()) for e, d in
                Roster.objects.filter(employee_id__in=ids, local_date__range=(start, end)).values_list('employee_id', 'local_date')}
    rostered |= {(str(e), d.isoformat()) for e, d in
                 Reg.objects.filter(employee_id__in=ids, local_date__range=(start, end), kind=Reg.Kind.SHIFT_CHANGE,
                                    status=Reg.Status.APPROVED).values_list('employee_id', 'local_date')}
    attendance = day_issues(employment_windows(emps, start, end, until=today()))

    def covered(ranges, d: str) -> str | None:
        x = date.fromisoformat(d)
        for rng, code in ranges:
            if getattr(rng, 'isempty', False):
                continue
            if (rng.lower is None or x >= rng.lower) and (rng.upper is None or x < rng.upper):
                return code
        return None

    rows = []
    for e in emps:
        win = windows.get(e['id'])
        if not win:
            continue
        ranges = assigned.get(e['id'], [])
        gaps = [d for d in _each(*win) if (e['id'], d) not in rostered and covered(ranges, d) is None]
        seen = attendance.get(e['id'], {})
        if not gaps and not seen.get('unscheduled'):
            continue
        codes = sorted({code for _, code in ranges})
        rows.append({'employeeId': e['id'], 'empCode': e['emp_code'], 'name': e['name_en'],
                     'department': e['department'] or 'No department',
                     'currentShift': ', '.join(codes) if codes else 'None',
                     'daysEmployed': (date.fromisoformat(win[1]) - date.fromisoformat(win[0])).days + 1,
                     'daysWithoutShift': len(gaps), 'firstDayWithoutShift': gaps[0] if gaps else '',
                     'unscheduledDays': len(seen.get('unscheduled', [])), 'missingDays': len(seen.get('missing', []))})
    rows.sort(key=lambda r: (-r['daysWithoutShift'], r['empCode']))
    period = (PayrollPeriod.objects.for_company(company_id).filter(bs_year=bs_year, bs_month=bs_month)
              .values('attendance_locked_at').first())
    return {
        'period': {'bsYear': bs_year, 'bsMonth': bs_month, 'startAd': start, 'endAd': end, 'days': b['days'],
                   'attendanceLocked': bool(period and period['attendance_locked_at'])},
        'salaried': len(windows),
        'totals': {'employees': len(rows), 'daysWithoutShift': sum(r['daysWithoutShift'] for r in rows),
                   'unscheduledDays': sum(r['unscheduledDays'] for r in rows)},
        'rows': rows, 'columns': REPORT_COLUMNS, 'filename': f'no-shift-{bs_year}-{bs_month:02d}',
    }
