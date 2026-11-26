"""
Working-time checks on the roster (Part 2 B).

Warnings only: nothing here blocks a roster or a pay run. Two kinds of limit, kept apart and named in every warning:

* Statutory limits come from the approved rule version `labour.working_time` (Labour Act 2074 Sec 28: 8 hours a day
  and 48 a week; Sec 30(1): overtime at most 4 hours a day and 24 a week; Sec 40: one weekly day off). Without an
  approved version those checks are skipped and the result says so (a pending version is never used).
* Company policy (setting `workforce.working_time`): the minimum rest between shifts (default 11 hours, ILO guidance;
  the Labour Act sets no minimum), the most working days in a row (default 6), and the evening and morning times for
  the Sec 33 check (transport for women whose work begins after sunset or before sunrise), which each site confirms.

Checks, per person, over the days asked for:
    rest              less rest than the company minimum between the end of one shift and the start of the next
    consecutive_days  more working days in a row than the company limit
    weekly_rest       a week (Sunday to Saturday) with fewer days off than the statutory weekly leave
    daily_hours       a shift longer than the normal day, or than the normal day plus the daily overtime cap
    weekly_hours      more scheduled hours in a week than the normal week, or than it plus the weekly overtime cap
    night_transport   a woman rostered on a shift that begins at or after the evening time or before the morning time

A day's schedule is its roster cell (a shift, or off); without one, the person's weekly-off weekdays and their shift
assignment decide, as for attendance. Public holidays and leave are not taken into account. Hours are the shift's
length less its break, as the attendance engine counts them; a night shift belongs to the day it starts.

Public interface:
- limits(company_id, on) -> {'statutory', 'statutoryStatus', 'policy'}
- schedule_warnings(company_id, employee_ids, start, end, overrides=None, max_warnings=...) -> dict
- report(user, query)
"""
from __future__ import annotations

from datetime import date, timedelta

from django.db.backends.postgresql.psycopg_any import DateRange

from hajiri.attendance.weekly_off import NOT_ROSTERED, roster_cells
from hajiri.core.auth import AuthUser, company_id_of, has_module
from hajiri.core.errors import BadRequestError, ForbiddenError, NotFoundError, ValidationError
from hajiri.core.validation import plain, validate
from hajiri.db.models import Branch, Crew, CrewMember, Employee, EmployeeAssignment, Shift, ShiftAssignment

from .serializers import WorkingTimeQueryIn

SETTING = 'workforce.working_time'
RULE = 'labour.working_time'
MAX_DAYS = 62
MAX_PEOPLE = 5000
MAX_WARNINGS = 2000
LOOKBACK = 14            # days read before the range, for rest, runs of working days and the first week
SHOW_DATES = 10

KINDS = ('rest', 'consecutive_days', 'weekly_rest', 'daily_hours', 'weekly_hours', 'night_transport')
COMPANY_POLICY = 'Company policy'
SEC = 'Labour Act 2074 Sec '


# ---------------------------------------------------------------- limits

def statutory_limits(on: date) -> tuple[dict | None, str]:
    """(value, status) of labour.working_time on a date: the approved version in force (read like the Labour Act HR
    rules of people/labour.py: approved_in_force, and a value the rule checks refuse is not used), else (None,
    'invalid', 'pending' when a version waits for approval, or 'missing')."""
    from hajiri.payroll.rule_schemas import rule_value_issues
    from hajiri.payroll.rules import approved_value, rules_in_force
    v = approved_value(RULE, on)
    if v is not None and rule_value_issues(RULE, v):
        return None, 'invalid'
    if isinstance(v, dict):
        try:
            return ({'dailyHours': float(v['dailyHours']), 'weeklyHours': float(v['weeklyHours']), 'otDayMin': int(v['otDayMin']),
                     'otWeekMin': int(v['otWeekMin']), 'weeklyRestDays': int(v['weeklyRestDays'])}, 'approved')
        except (KeyError, TypeError, ValueError):
            return None, 'invalid'
    pending = rules_in_force(str(on)).filter(rule_key=RULE, jurisdiction='NP', approved_at__isnull=True).exists()
    return None, 'pending' if pending else 'missing'


def company_policy(company_id: str) -> dict:
    """The company's working-time policy with the defaults filled in (the defaults when it was never saved)."""
    from hajiri.company_settings.service import get_setting, parse_setting
    try:
        return parse_setting(SETTING, get_setting(company_id, SETTING) or {})
    except ValidationError:
        return parse_setting(SETTING, {})


def limits(company_id: str, on: date) -> dict:
    statutory, status = statutory_limits(on)
    return {'statutory': statutory, 'statutoryStatus': status, 'policy': company_policy(company_id)}


# ---------------------------------------------------------------- the schedule

def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(':')
    return int(h) * 60 + int(m)


def _shifts(company_id: str) -> dict[str, dict]:
    out = {}
    for sid, code, st, et, brk in Shift.objects.for_company(company_id).values_list('id', 'code', 'start_time', 'end_time',
                                                                                     'break_minutes'):
        start, end = st.hour * 60 + st.minute, et.hour * 60 + et.minute
        span = (end - start) % 1440 or 1440
        out[str(sid)] = {'code': code, 'start': start, 'span': span, 'minutes': max(0, span - (brk or 0)),
                         'startText': st.strftime('%H:%M')}
    return out


def _schedules(company_id: str, ids: list[str], lo: date, hi: date, overrides: dict | None):
    """({employee_id: person row}, {employee_id: {date: shift id or None}}) over [lo, hi] within each employment."""
    cells = roster_cells(ids, lo, hi)
    for k, v in (overrides or {}).items():
        if v is NOT_ROSTERED:
            cells.pop(k, None)
        else:
            cells[k] = v
    people = {str(r['id']): r for r in Employee.objects.for_company(company_id).filter(pk__in=ids)
              .values('id', 'emp_code', 'name_en', 'gender', 'weekly_off_days', 'join_date', 'exit_date')}
    assigned: dict[str, list] = {}
    for e, v, s in (ShiftAssignment.objects.for_company(company_id)
                    .filter(employee_id__in=list(people), valid__overlap=DateRange(lo, hi, '[]'))
                    .values_list('employee_id', 'valid', 'shift_id')):
        assigned.setdefault(str(e), []).append((v.lower, v.upper, str(s) if s else None))
    out: dict[str, dict] = {}
    for eid, p in people.items():
        offs = set(p['weekly_off_days'] or [])
        spans = assigned.get(eid, ())
        days: dict[date, str | None] = {}
        d, last = max(lo, p['join_date'] or lo), min(hi, p['exit_date'] or hi)
        while d <= last:
            key = (eid, d.isoformat())
            if key in cells:
                days[d] = cells[key]
            elif (d.weekday() + 1) % 7 in offs:          # weekly_off_days: 0 = Sunday ... 6 = Saturday
                days[d] = None
            else:
                days[d] = next((s for a, b, s in spans if (a is None or a <= d) and (b is None or d < b)), None)
            d += timedelta(days=1)
        out[eid] = days
    return people, out


def _sunday(d: date) -> date:
    return d - timedelta(days=(d.weekday() + 1) % 7)


def _h(minutes: float) -> str:
    v = round(minutes / 60, 1)
    return f'{int(v)}' if v == int(v) else f'{v}'


# ---------------------------------------------------------------- the checks

def _check(p: dict, days: dict, shifts: dict, start: date, end: date, stat: dict | None, policy: dict, out: list) -> None:
    who = {'employeeId': str(p['id']), 'empCode': p['emp_code'], 'name': p['name_en']}

    def add(kind, d, message, basis, **extra):
        out.append({'kind': kind, **who, 'date': d.isoformat(), 'message': message, 'basis': basis, **extra})

    ordered = sorted(days)
    min_rest = float(policy['minRestHours']) * 60
    max_run = int(policy['maxConsecutiveDays'])
    prev = None                  # (date, end in absolute minutes, shift code) of the last shift
    run: list[date] = []

    def close_run(open_ended: bool):
        if len(run) > max_run and run[-1] >= start and run[0] <= end:
            first_over = max(run[max_run], start)
            more = 'at least ' if open_ended else ''
            add('consecutive_days', first_over, f'{more}{len(run)} working days in a row, {run[0].isoformat()} to '
                f'{run[-1].isoformat()} (company limit {max_run})', COMPANY_POLICY, days=len(run))

    for d in ordered:
        info = shifts.get(days[d]) if days[d] else None
        if info is None:
            close_run(False)
            run = []
            continue
        run.append(d)
        begins = d.toordinal() * 1440 + info['start']
        if prev and start <= d <= end:
            gap = begins - prev[1]
            if gap < min_rest:
                what = 'overlaps the shift before' if gap < 0 else f'{_h(gap)} h of rest'
                add('rest', d, f"{info['code']} on {d.isoformat()}: {what} ({prev[2]} on {prev[0].isoformat()}); company "
                    f"minimum {_h(min_rest)} h", f'{COMPANY_POLICY} (ILO guidance; no statutory minimum)', restHours=round(gap / 60, 1))
        prev = (d, begins + info['span'], info['code'])
    close_run(bool(ordered) and days[ordered[-1]] is not None)

    if stat:
        normal_day = stat['dailyHours'] * 60
        by_shift: dict[str, list[date]] = {}
        for d in ordered:
            if days[d] and days[d] in shifts and start <= d <= end and shifts[days[d]]['minutes'] > normal_day:
                by_shift.setdefault(days[d], []).append(d)
        for sid, ds in by_shift.items():
            info = shifts[sid]
            over_cap = info['minutes'] > normal_day + stat['otDayMin']
            add('daily_hours', ds[0], f"{info['code']} is {_h(info['minutes'])} h: {_h(info['minutes'] - normal_day)} h over the normal "
                f"{_h(normal_day)} h day on {len(ds)} day(s)" + (f", beyond the {_h(stat['otDayMin'])} h daily overtime cap" if over_cap else ''),
                SEC + ('28, 30(1)' if over_cap else '28'), days=len(ds), dates=[x.isoformat() for x in ds[:SHOW_DATES]])
        normal_week = stat['weeklyHours'] * 60
        sunday = _sunday(start)
        while sunday <= end:
            week = [sunday + timedelta(days=i) for i in range(7)]
            if all(d in days for d in week):          # the whole week within the employment and the days read
                worked = sum(shifts[days[d]]['minutes'] for d in week if days[d] in shifts)
                off = sum(1 for d in week if days[d] not in shifts)
                label = f'{week[0].isoformat()} to {week[-1].isoformat()}'
                if off < stat['weeklyRestDays']:
                    add('weekly_rest', max(week[0], start), f'no day off in the week {label}', SEC + '40 (weekly leave)')
                if worked > normal_week:
                    over_cap = worked > normal_week + stat['otWeekMin']
                    add('weekly_hours', max(week[0], start), f'{_h(worked)} h scheduled in the week {label}: {_h(worked - normal_week)} h '
                        f'over the normal {_h(normal_week)} h' + (f", beyond the {_h(stat['otWeekMin'])} h weekly overtime cap" if over_cap else ''),
                        SEC + ('28, 30(1)' if over_cap else '28'), hours=round(worked / 60, 1))
            sunday += timedelta(days=7)

    if policy['nightTransportCheck'] and p['gender'] == Employee.Gender.FEMALE:
        evening, morning = _minutes(policy['sunsetFrom']), _minutes(policy['sunriseUntil'])
        by_shift = {}
        for d in ordered:
            info = shifts.get(days[d]) if days[d] else None
            if info and start <= d <= end and (info['start'] >= evening or info['start'] < morning):
                by_shift.setdefault(days[d], []).append(d)
        for sid, ds in by_shift.items():
            add('night_transport', ds[0], f"{shifts[sid]['code']} begins at {shifts[sid]['startText']}: transport to and from work is "
                f"due on {len(ds)} day(s)", SEC + '33 (the evening and morning times are company settings)', days=len(ds),
                dates=[x.isoformat() for x in ds[:SHOW_DATES]])


def schedule_warnings(company_id: str, employee_ids, start: date, end: date, overrides: dict | None = None,
                      max_warnings: int = MAX_WARNINGS) -> dict:
    """
    The working-time warnings of these people over [start, end], for the roster as stored with `overrides` applied
    ({(employee_id, 'YYYY-MM-DD'): shift id, None for off, or NOT_ROSTERED for a cell about to be removed}).
    Returns {'warnings' (at most max_warnings, by person then date), 'counts' {kind: n}, 'truncated', 'limits'}.
    """
    ids = sorted({str(e) for e in employee_ids})
    lim = limits(company_id, start)
    out: list[dict] = []
    if ids:
        lo, hi = min(start - timedelta(days=LOOKBACK), _sunday(start)), _sunday(end) + timedelta(days=6)
        people, schedules = _schedules(company_id, ids, lo, hi, overrides)
        shifts = _shifts(company_id)
        for eid in ids:
            if eid in people:
                _check(people[eid], schedules[eid], shifts, start, end, lim['statutory'], lim['policy'], out)
    out.sort(key=lambda w: (w['empCode'] or '', w['date'], KINDS.index(w['kind'])))
    counts = {k: 0 for k in KINDS}
    for w in out:
        counts[w['kind']] += 1
    return {'warnings': out[:max_warnings], 'counts': counts, 'truncated': len(out) > max_warnings, 'limits': lim}


# ---------------------------------------------------------------- the report

def report(user: AuthUser, query: dict) -> dict:
    """GET /workforce/working-time: the warnings of the roster as it stands, for everyone active (or one crew's
    members, or the people of one branch) over at most 62 days. Attendance administrators and HR."""
    if not has_module(user, 'attendance'):
        raise ForbiddenError('requires role hr or attendance_admin')
    company_id = company_id_of(user)
    q = plain(validate(WorkingTimeQueryIn, query))
    start, end = date.fromisoformat(q['from']), date.fromisoformat(q['to'])
    if end < start:
        raise BadRequestError('to must be on or after from')
    if (end - start).days >= MAX_DAYS:
        raise BadRequestError(f'check at most {MAX_DAYS} days at a time')
    span = DateRange(start, end, '[]')
    if q.get('crewId'):
        if not Crew.objects.for_company(company_id).filter(pk=q['crewId']).exists():
            raise NotFoundError('crew not found')
        ids = set(CrewMember.objects.for_company(company_id).filter(crew_id=q['crewId'], valid__overlap=span)
                  .values_list('employee_id', flat=True))
    elif q.get('branchId'):
        if not Branch.objects.for_company(company_id).filter(pk=q['branchId']).exists():
            raise NotFoundError('branch not found')
        ids = set(EmployeeAssignment.objects.for_company(company_id).filter(branch_id=q['branchId'], valid__overlap=span)
                  .values_list('employee_id', flat=True))
    else:
        ids = set(Employee.objects.for_company(company_id).filter(status=Employee.Status.ACTIVE).values_list('id', flat=True))
    if len(ids) > MAX_PEOPLE:
        raise BadRequestError(f'that is {len(ids)} people; check one crew or branch at a time')
    result = schedule_warnings(company_id, ids, start, end)
    return {'from': q['from'], 'to': q['to'], 'people': len(ids), **result}
