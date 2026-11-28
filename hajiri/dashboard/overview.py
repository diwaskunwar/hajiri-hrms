"""The dashboard overview: counters with trends, today's ring and charts, for a chosen range.

Ranges (Nepal dates, weeks Sunday to Saturday, months are Bikram Sambat months like payroll):
this_week (Sunday to today: on a Sunday, today only), last_week, this_month (the 1st of this BS month to today: on
the 1st, today only), last_month (the whole previous BS month), last_3_months (from the 1st of the BS month two back),
custom (from/to, up to a year, not after today). Changes compare with the same number of days just before.

Who sees what: HR, administrators and executives see the whole active company; a manager sees themselves and the
people they manage (reports.service.team); anyone else gets nothing here (their own numbers are on Home).

Built for speed on a remote database: a handful of grouped queries (attendance by day and status, by department,
leave by type, people's join and exit dates), never one query per person or per day. Attendance counts only the
newest version of each person's day.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from django.db.models import Count, Exists, F, OuterRef, Q, Sum

from hajiri.core.auth import AuthUser, company_id_of, has_role
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError, ForbiddenError
from hajiri.db.models import AttendanceDay, Employee, EmployeeAssignment, LeaveRequest, WorkflowInstance

RANGES = ('this_week', 'last_week', 'this_month', 'last_month', 'last_3_months', 'custom')
CAME = ('Present', 'HalfDay', 'Incomplete', 'WFH')        # days someone worked (late is counted from late_min)
WORKDAY = CAME + ('Absent', 'OnLeave', 'HalfDayLeave')    # days that count toward attendance %


def _scope(user: AuthUser):
    """(company id, Q on employee_id, whole company?) or ForbiddenError."""
    cid = company_id_of(user)
    if has_role(user, 'hr', 'executive', 'attendance_admin'):
        return cid, Q(), True
    if has_role(user, 'manager') and user.employee_id:
        from hajiri.reports.service import team
        return cid, team(user), False
    raise ForbiddenError('the overview is for HR, executives and managers')


def _latest(qs, cid):
    newer = AttendanceDay.objects.for_company(cid).filter(employee=OuterRef('employee'), local_date=OuterRef('local_date'),
                                                          version__gt=OuterRef('version'))
    return qs.exclude(Exists(newer))


def _pct(part, whole):
    return round(100 * part / whole, 1) if whole else None


def _period(cid, who, start: date, end: date) -> dict:
    """Per-day counts and totals for [start, end]."""
    rows = (_latest(AttendanceDay.objects.for_company(cid).filter(who, local_date__range=(start, end)), cid)
            .values('local_date', 'status')
            .annotate(n=Count('id'), late=Count('id', filter=Q(late_min__gt=0)), worked=Sum('worked_min'), ot=Sum('ot_min')))
    days: dict[date, dict] = {}
    tot = defaultdict(int)
    for r in rows:
        d = days.setdefault(r['local_date'], {'present': 0, 'late': 0, 'absent': 0, 'leave': 0, 'work': 0})
        s, n = r['status'], r['n']
        if s in CAME:
            d['present'] += n - r['late']
            d['late'] += r['late']
            tot['came'] += n
            tot['late'] += r['late']
            tot['worked'] += r['worked'] or 0
            tot['ot'] += r['ot'] or 0
        elif s == 'Absent':
            d['absent'] += n
            tot['absent'] += n
        elif s in ('OnLeave', 'HalfDayLeave'):
            d['leave'] += n
            tot['leave'] += n
        if s in WORKDAY:
            d['work'] += n
            tot['work'] += n
    series = []
    cur = start
    while cur <= end:
        d = days.get(cur, {'present': 0, 'late': 0, 'absent': 0, 'leave': 0, 'work': 0})
        series.append({'date': cur.isoformat(), **{k: v for k, v in d.items() if k != 'work'},
                       'rate': _pct(d['present'] + d['late'], d['work'])})
        cur += timedelta(days=1)
    return {'series': series, 'rate': _pct(tot['came'], tot['work']), 'late': tot['late'], 'absent': tot['absent'],
            'leave': tot['leave'], 'otHours': round(tot['ot'] / 60), 'avgHours': round(tot['worked'] / 60 / tot['came'], 1) if tot['came'] else None}


def _change(now, before):
    if now is None or before is None:
        return None
    return round(now - before, 1)


def _bs_month(y: int, m: int, shift: int) -> tuple[int, int]:
    n = y * 12 + (m - 1) + shift
    return n // 12, n % 12 + 1


def resolve_range(key: str, today: date, from_: str | None = None, to: str | None = None) -> tuple[date, date, str]:
    """(start, end, label) of a named range."""
    from engines.bs_calendar import BS_MONTH_NAMES_EN, ad_to_bs, bs_month_bounds
    if key == 'custom':
        try:
            a, b = date.fromisoformat(str(from_)), min(date.fromisoformat(str(to)), today)
        except (TypeError, ValueError):
            raise BadRequestError('choose a from and to date') from None
        if a > b or (b - a).days > 366:
            raise BadRequestError('the custom range must be from an earlier date, at most a year long')
        return a, b, f"{a:%d %b} – {b:%d %b %Y}"
    sunday = today - timedelta(days=(today.weekday() + 1) % 7)
    if key == 'this_week':
        return sunday, today, 'This week'
    if key == 'last_week':
        return sunday - timedelta(days=7), sunday - timedelta(days=1), 'Last week'
    bs = ad_to_bs(today)
    name = lambda y, m: f'{BS_MONTH_NAMES_EN[m - 1]} {y}'  # noqa: E731
    if key == 'last_month':
        y, m = _bs_month(bs.year, bs.month, -1)
        b = bs_month_bounds(y, m)
        return date.fromisoformat(b['startAd']), date.fromisoformat(b['endAd']), name(y, m)
    if key == 'last_3_months':
        y, m = _bs_month(bs.year, bs.month, -2)
        return date.fromisoformat(bs_month_bounds(y, m)['startAd']), today, f'{BS_MONTH_NAMES_EN[m - 1]} – {name(bs.year, bs.month)}'
    b = bs_month_bounds(bs.year, bs.month)                                   # this_month (the default)
    return date.fromisoformat(b['startAd']), today, name(bs.year, bs.month)


def overview(user: AuthUser, range_key: str = 'this_month', from_: str | None = None, to: str | None = None) -> dict:
    cid, who, company = _scope(user)
    range_key = range_key if range_key in RANGES else 'this_month'
    today = npt_today()
    start, end, label = resolve_range(range_key, today, from_, to)
    days = (end - start).days + 1
    prev_end, prev_start = start - timedelta(days=1), start - timedelta(days=days)

    cur, prev = _period(cid, who, start, end), _period(cid, who, prev_start, prev_end)

    # People: active now, and month by month for the last six months (from join and exit dates).
    people = list(Employee.objects.for_company(cid).filter(Q() if company else Q(id__in=_ids(cid, user)))
                  .values('id', 'join_date', 'exit_date', 'status'))
    active = [p for p in people if not p['exit_date'] or p['exit_date'] > today]
    months = []
    m = date(today.year, today.month, 1)
    for _ in range(6):
        months.append(m)
        m = date(m.year - (m.month == 1), (m.month - 2) % 12 + 1, 1)
    months.reverse()
    trend = []
    for m in months:
        nxt = date(m.year + (m.month == 12), m.month % 12 + 1, 1)
        end_m = min(nxt - timedelta(days=1), today)
        trend.append({'month': m.strftime('%b'),
                      'count': sum(1 for p in people if (p['join_date'] or date.min) <= end_m and (not p['exit_date'] or p['exit_date'] > end_m)),
                      'joined': sum(1 for p in people if p['join_date'] and m <= p['join_date'] <= end_m),
                      'left': sum(1 for p in people if p['exit_date'] and m <= p['exit_date'] <= end_m)})
    joined_range = sum(1 for p in people if p['join_date'] and start <= p['join_date'] <= end)
    left_range = sum(1 for p in people if p['exit_date'] and start <= p['exit_date'] <= end)

    # Today's ring.
    t = {r['status']: (r['n'], r['late']) for r in
         _latest(AttendanceDay.objects.for_company(cid).filter(who, local_date=today), cid)
         .values('status').annotate(n=Count('id'), late=Count('id', filter=Q(late_min__gt=0)))}
    came = sum(t.get(s, (0, 0))[0] for s in CAME)
    late_today = sum(t.get(s, (0, 0))[1] for s in CAME)
    off = sum(t.get(s, (0, 0))[0] for s in ('WeeklyOff', 'Holiday', 'OffShift'))
    on_leave = sum(t.get(s, (0, 0))[0] for s in ('OnLeave', 'HalfDayLeave'))
    absent = t.get('Absent', (0, 0))[0]
    expected = max(0, len(active) - off)
    today_ring = {'expected': expected, 'onTime': came - late_today, 'late': late_today, 'leave': on_leave, 'absent': absent,
                  'notIn': max(0, expected - came - on_leave - absent)}

    # Departments: attendance % in the range, by the person's department today.
    dept = defaultdict(lambda: [0, 0, ''])
    unit = (EmployeeAssignment.objects.for_company(cid).filter(employee=OuterRef('employee'), valid__contains=today)
            .values('org_unit__name_en')[:1])
    for r in (_latest(AttendanceDay.objects.for_company(cid).filter(who, local_date__range=(start, end), status__in=WORKDAY), cid)
              .annotate(unit=unit_subquery(unit)).values('unit')
              .annotate(work=Count('id'), came=Count('id', filter=Q(status__in=CAME)))):
        name = r['unit'] or 'No department'
        dept[name][0] += r['came']
        dept[name][1] += r['work']
    departments = sorted(({'label': k, 'rate': _pct(v[0], v[1]), 'days': v[1]} for k, v in dept.items() if v[1]),
                         key=lambda x: -(x['rate'] or 0))[:10]

    # Leave by type: approved days overlapping the range.
    leave = (LeaveRequest.objects.for_company(cid).filter(who, status=LeaveRequest.Status.APPROVED, from_date__lte=end, to_date__gte=start)
             .values(label=F('leave_type__name_en')).annotate(days=Sum('days_requested')).order_by('-days'))
    leave_types = [{'label': r['label'], 'count': float(r['days'] or 0)} for r in leave if r['days']]

    waiting = (WorkflowInstance.objects.for_company(cid).filter(state='pending').count() if company else None)

    period = 'before'
    return {
        'range': range_key, 'label': label, 'from': start.isoformat(), 'to': end.isoformat(), 'days': days,
        'scope': 'company' if company else 'team',
        'kpis': [
            {'key': 'rate', 'label': 'Attendance', 'value': cur['rate'], 'unit': '%', 'change': _change(cur['rate'], prev['rate']),
             'changeLabel': f'vs {period}', 'spark': [d['rate'] for d in cur['series']], 'link': '/attendance', 'goodUp': True},
            {'key': 'late', 'label': 'Late arrivals', 'value': cur['late'], 'unit': '', 'change': cur['late'] - prev['late'],
             'changeLabel': f'vs {period}', 'spark': [d['late'] for d in cur['series']], 'link': '/attendance/exceptions', 'goodUp': False},
            {'key': 'leave', 'label': 'Leave days', 'value': cur['leave'], 'unit': '', 'change': cur['leave'] - prev['leave'],
             'changeLabel': f'vs {period}', 'spark': [d['leave'] for d in cur['series']], 'link': '/leave'},
            {'key': 'overtime', 'label': 'Overtime', 'value': cur['otHours'], 'unit': 'h', 'change': cur['otHours'] - prev['otHours'],
             'changeLabel': f'vs {period}', 'spark': None, 'link': '/attendance/overtime', 'goodUp': False},
        ],
        'people': {'count': len(active), 'joined': joined_range, 'left': left_range, 'link': '/employees'},
        'waiting': waiting,
        'today': today_ring,
        'attendance': cur['series'],
        'departments': departments,
        'leaveTypes': leave_types,
        'headcount': trend,
        'avgHours': cur['avgHours'],
    }


def unit_subquery(unit_qs):
    from django.db.models import Subquery
    return Subquery(unit_qs)


def _ids(cid: str, user: AuthUser) -> list[str]:
    """A manager's people: themselves and the people they manage today."""
    from hajiri.reports.service import team
    return list(Employee.objects.for_company(cid).filter(team(user, 'id')).values_list('id', flat=True))
