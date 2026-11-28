"""
"My dashboard": cards each person picks for themselves.

Every card has a key, a plain title and description, the roles that may add it, and a function that returns
{value, label, detail?, items?, link}. The link is where clicking the card goes for the detail (drill-down). Only
cards the person may see are offered or computed; one that fails shows "could not load" and the rest still work.
A person who has never chosen gets the defaults for their roles.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable

from django.db import transaction
from django.db.models import F, Q
from django.db.models.functions import ExtractDay, ExtractMonth, Now

from hajiri.core.auth import AuthUser, company_id_of, has_role
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError
from hajiri.db.models import (
    DashboardLayout, Employee, EmployeeDocument, HiringApplication, HiringJob, LeaveRequest, Task,
)

log = logging.getLogger('hajiri.dashboard')

EVERYONE = ()
MANAGERS = ('manager', 'hr')
HR = ('hr',)
PAYROLL = ('hr', 'payroll_admin')
EXEC = ('hr', 'executive')


@dataclass(frozen=True)
class Card:
    key: str
    title: str
    description: str
    group: str
    roles: tuple
    compute: Callable
    needs_employee: bool = False
    wide: bool = False          # charts take two columns


def _ctx(user: AuthUser) -> dict:
    return {'user': user, 'cid': company_id_of(user), 'today': npt_today(), 'cache': {}}


def _me(c):
    if 'me' not in c['cache']:
        from hajiri.dashboard.services import me
        c['cache']['me'] = me(c['user'])
    return c['cache']['me']


def _exec(c):
    if 'exec' not in c['cache']:
        from hajiri.dashboard.services import executive
        c['cache']['exec'] = executive(c['user'])
    return c['cache']['exec']


def _tile(c, key):
    return next((t['value'] for t in _exec(c)['tiles'] if t['key'] == key), 0)


# ---------------------------------------------------------------- my own

def my_leave(c):
    b = _me(c)['leaveBalances']
    return {'value': f"{float(b[0]['balance']):g} days" if b else '—', 'label': b[0]['name_en'] if b else 'No leave set up',
            'items': [{'label': x['name_en'], 'value': f"{float(x['balance']):g} days"} for x in b[:5]], 'link': '/me/leave'}


def my_month(c):
    m = _me(c)['month']
    by = m['byStatus']
    present = sum(n for s, n in by.items() if s in ('present', 'late', 'half_day', 'incomplete'))
    return {'value': present, 'label': f"days worked in {m['bs']}", 'detail': f"{by.get('absent', 0)} absent · {m['lateMin']} minutes late",
            'link': '/me/attendance'}


def my_tasks(c):
    soon = c['today'] + timedelta(days=7)
    qs = (Task.objects.for_company(c['cid']).filter(task_assignees__user_id=c['user'].id, completed_at__isnull=True,
                                                    archived_at__isnull=True))
    due = qs.filter(due_date__lte=soon)
    late = qs.filter(due_date__lt=c['today']).count()
    return {'value': due.count(), 'label': 'tasks due in the next 7 days', 'detail': f'{late} overdue' if late else 'nothing overdue',
            'items': [{'label': t['title'], 'value': t['due_date'].isoformat()} for t in due.order_by('due_date').values('title', 'due_date')[:5]],
            'link': '/tasks'}


def my_requests(c):
    p = _me(c)['pendingRequests']
    return {'value': len(p), 'label': 'of my requests are waiting for a decision',
            'items': [{'label': r.get('title') or r.get('kind', '').replace('_', ' '), 'value': ''} for r in p[:5]], 'link': '/approvals'}


# ---------------------------------------------------------------- managers

def approvals(c):
    from hajiri.workflow.service import inbox_count
    n = inbox_count(c['user'])
    return {'value': n, 'label': 'requests waiting for my approval', 'link': '/approvals'}


def team_today(c):
    """Everyone the person may see on Team Today (the company for HR and attendance, their team for a manager)."""
    from hajiri.dashboard.services import team_today as rows_for
    rows = rows_for(c['user'], c['today'].isoformat())
    came = ('present', 'late', 'half_day', 'incomplete', 'wfh')
    present = sum(1 for r in rows if r.get('status') in came)
    late = sum(1 for r in rows if (r.get('late_min') or 0) > 0)
    absent = sum(1 for r in rows if r.get('status') == 'absent')
    return {'value': present, 'label': f'of {len(rows)} people in today', 'detail': f'{late} late · {absent} absent',
            'link': '/attendance'}


def team_leave(c):
    end = c['today'] + timedelta(days=7)
    qs = (LeaveRequest.objects.for_company(c['cid']).filter(status=LeaveRequest.Status.APPROVED, from_date__lte=end,
                                                            to_date__gte=c['today']))
    if not has_role(c['user'], 'hr') and c['user'].employee_id:
        from hajiri.reports.service import team
        qs = qs.filter(team(c['user']))
    rows = list(qs.order_by('from_date').values('from_date', 'to_date', name=F('employee__name_en'))[:8])
    return {'value': len(rows), 'label': 'people on leave in the next 7 days',
            'items': [{'label': r['name'], 'value': f"{r['from_date']:%d %b} – {r['to_date']:%d %b}"} for r in rows], 'link': '/leave'}


# ---------------------------------------------------------------- HR

def headcount(c):
    emps = Employee.objects.for_company(c['cid'])
    month_ago = c['today'] - timedelta(days=30)
    joined = emps.filter(join_date__gt=month_ago, join_date__lte=c['today']).count()
    left = emps.filter(exit_date__gt=month_ago, exit_date__lte=c['today']).count()
    return {'value': emps.filter(status=Employee.Status.ACTIVE).count(), 'label': 'people working here',
            'detail': f'{joined} joined · {left} left in the last 30 days', 'link': '/employees'}


def probation(c):
    end = c['today'] + timedelta(days=30)
    rows = list(Employee.objects.for_company(c['cid']).filter(status=Employee.Status.ACTIVE, confirmed_on__isnull=True,
                                                              probation_end__range=(c['today'], end))
                .order_by('probation_end').values('name_en', 'probation_end')[:8])
    return {'value': len(rows), 'label': 'probations ending in 30 days',
            'items': [{'label': r['name_en'], 'value': f"{r['probation_end']:%d %b}"} for r in rows], 'link': '/employees/onboarding'}


def documents(c):
    end = c['today'] + timedelta(days=30)
    qs = EmployeeDocument.objects.for_company(c['cid']).filter(is_current=True, deleted_at__isnull=True)
    expiring = qs.filter(expiry_date__range=(c['today'], end)).count()
    pending = qs.filter(status=EmployeeDocument.Status.PENDING).count()
    return {'value': pending, 'label': 'documents waiting to be checked', 'detail': f'{expiring} expiring in 30 days',
            'link': '/employees/documents'}


def birthdays(c):
    days = [c['today'] + timedelta(days=i) for i in range(8)]
    q = Q()
    for d in days:
        q |= Q(m=d.month, d=d.day)
    rows = list(Employee.objects.for_company(c['cid']).filter(status=Employee.Status.ACTIVE, dob__isnull=False)
                .annotate(m=ExtractMonth('dob'), d=ExtractDay('dob')).filter(q).values('name_en', 'm', 'd'))
    order = {(d.month, d.day): i for i, d in enumerate(days)}
    rows.sort(key=lambda r: order[(r['m'], r['d'])])
    return {'value': len(rows), 'label': 'birthdays this week',
            'items': [{'label': r['name_en'], 'value': 'today' if order[(r['m'], r['d'])] == 0 else days[order[(r['m'], r['d'])]].strftime('%a %d %b')}
                      for r in rows[:8]], 'link': '/people'}


def hiring(c):
    jobs = HiringJob.objects.for_company(c['cid']).filter(status=HiringJob.Status.OPEN).count()
    active = HiringApplication.objects.for_company(c['cid']).filter(status=HiringApplication.Status.ACTIVE).count()
    return {'value': jobs, 'label': 'open jobs', 'detail': f'{active} candidates in progress', 'link': '/hiring'}


# ---------------------------------------------------------------- payroll

def payroll(c):
    from hajiri.dashboard.services import _pay_run_for
    from hajiri.core.bsdate import bs_month_name
    r = _pay_run_for(c['user'], c['cid'])
    if not r:
        return {'value': '—', 'label': 'no pay run yet', 'link': '/payroll'}
    return {'value': r['status'].replace('_', ' ').capitalize(), 'label': f"pay run for {bs_month_name(r['bs_year'], r['bs_month'])} {r['bs_year']}",
            'detail': f"{r['headcount']} payslips · net Rs {float(r['net']):,.0f}", 'link': f"/payroll/runs/{r['id']}"}


def deposits(c):
    from hajiri.finance.statutory import calendar
    items = calendar(c['cid'], c['today'])
    over = [i for i in items if i['status'] == 'overdue']
    return {'value': len(items), 'label': 'tax and fund deposits coming up', 'detail': f'{len(over)} overdue' if over else 'none overdue',
            'items': [{'label': i['title'], 'value': i['dueOn']} for i in items[:5]], 'link': '/finance'}


# ---------------------------------------------------------------- executive

def people_cost(c):
    from hajiri.dashboard.services import _pay_run_for
    r = _pay_run_for(c['user'], c['cid'])
    if not r:
        return {'value': '—', 'label': 'salary cost (no locked pay run yet)', 'link': '/insights'}
    return {'value': f"Rs {float(r['gross']):,.0f}", 'label': 'gross salary in the latest pay run',
            'detail': f"{r['headcount']} people", 'link': '/insights'}


def attrition(c):
    year_ago = c['today'] - timedelta(days=365)
    left = Employee.objects.for_company(c['cid']).filter(exit_date__range=(year_ago, c['today'])).count()
    head = Employee.objects.for_company(c['cid']).filter(status=Employee.Status.ACTIVE).count()
    pct = round(100 * left / head, 1) if head else 0
    return {'value': f'{pct}%', 'label': 'left in the last 12 months', 'detail': f'{left} people', 'link': '/insights'}


def attendance_rate(c):
    trend = [t['presentPct'] for t in _exec(c)['trend'] if t['presentPct'] is not None]
    avg = round(sum(trend) / len(trend), 1) if trend else None
    return {'value': f'{avg}%' if avg is not None else '—', 'label': 'average attendance, last 30 days', 'link': '/insights'}


# ---------------------------------------------------------------- charts and lists (analytics reused)

def _ins(c):
    if 'ins' not in c['cache']:
        from hajiri.insights.services import insights
        c['cache']['ins'] = insights(c['user'], {})
    return c['cache']['ins']


def headcount_trend(c):
    h = _ins(c)['headcount']
    last = h[-1] if h else {}
    return {'value': last.get('headcount', 0), 'label': 'people now', 'link': '/insights',
            'chart': {'type': 'column', 'labels': [m['short'] for m in h],
                      'series': [{'key': 'j', 'label': 'Joined', 'values': [m['joins'] for m in h]},
                                 {'key': 'l', 'label': 'Left', 'values': [m['exits'] for m in h]}]}}


def departments(c):
    d = [x for x in _ins(c)['departments'] if x.get('count')]
    return {'value': len(d), 'label': 'departments', 'link': '/employees/structure',
            'chart': {'type': 'donut', 'data': [{'label': x['label'], 'count': x['count']} for x in d[:8]]}}


def gender(c):
    g = [x for x in _ins(c)['gender'] if x.get('count')]
    return {'value': sum(x['count'] for x in g), 'label': 'people', 'link': '/insights',
            'chart': {'type': 'donut', 'data': [{'label': x['label'], 'count': x['count']} for x in g]}}


def attendance_trend(c):
    a = _ins(c)['attendance']
    return {'value': f"{a[-1]['absenteeismPct']}%" if a and a[-1]['absenteeismPct'] is not None else '—',
            'label': 'absent last month', 'link': '/attendance',
            'chart': {'type': 'line', 'suffix': '%', 'labels': [m['short'] for m in a],
                      'series': [{'key': 'a', 'label': 'Absent', 'values': [m['absenteeismPct'] for m in a]},
                                 {'key': 'l', 'label': 'Late', 'values': [m.get('latePct') for m in a]}]}}


def daily_attendance(c):
    t = _exec(c)['trend']
    vals = [x['presentPct'] for x in t]
    return {'value': f'{vals[-1]}%' if vals and vals[-1] is not None else '—', 'label': 'present today', 'link': '/attendance',
            'chart': {'type': 'line', 'suffix': '%', 'labels': [x['date'][5:] for x in t],
                      'series': [{'key': 'p', 'label': 'Present', 'values': vals}]}}


def cost_trend(c):
    k = [m for m in _ins(c)['cost']]
    if all(m.get('suppressed') for m in k):
        return {'value': '—', 'label': 'hidden (too few people)', 'link': '/insights'}
    last = next((m for m in reversed(k) if m.get('totalCost')), None)
    return {'value': f"Rs {last['totalCost']:,.0f}" if last else '—', 'label': 'people cost, latest month', 'link': '/insights',
            'chart': {'type': 'column', 'money': True, 'labels': [m['short'] for m in k],
                      'series': [{'key': 'c', 'label': 'Total cost', 'values': [m.get('totalCost') or 0 for m in k]}]}}


def overtime(c):
    o = _ins(c)['overtime']
    return {'value': f"{o[-1]['approvedHours']} h" if o else '—', 'label': 'overtime approved last month', 'link': '/attendance/overtime',
            'chart': {'type': 'column', 'labels': [m['short'] for m in o],
                      'series': [{'key': 'a', 'label': 'Approved', 'values': [m['approvedHours'] for m in o]},
                                 {'key': 'd', 'label': 'Worked', 'values': [m['detectedHours'] for m in o]}]}}


def leave_types(c):
    lv = _ins(c)['leave']
    return {'value': f"{sum(x['days'] for x in lv):g} days", 'label': 'leave taken this year', 'link': '/leave',
            'chart': {'type': 'bars', 'data': [{'label': x['type'], 'value': x['days']} for x in lv]}}


def on_leave_today(c):
    from hajiri.reports.service import team
    qs = LeaveRequest.objects.for_company(c['cid']).filter(status=LeaveRequest.Status.APPROVED, from_date__lte=c['today'],
                                                           to_date__gte=c['today'])
    if not has_role(c['user'], 'hr') and c['user'].employee_id:
        qs = qs.filter(team(c['user']))
    rows = list(qs.order_by('employee__name_en').values('to_date', name=F('employee__name_en'), kind=F('leave_type__name_en'))[:10])
    return {'value': len(rows), 'label': 'on leave today', 'link': '/leave',
            'items': [{'label': r['name'], 'value': f"{r['kind']} until {r['to_date']:%d %b}"} for r in rows]}


def late_today(c):
    from hajiri.dashboard.services import team_today as rows_for
    rows = rows_for(c['user'], c['today'].isoformat())
    late = [r for r in rows if (r.get('late_min') or 0) > 0]
    absent = [r for r in rows if r.get('status') == 'absent']
    items = [{'label': r['name_en'], 'value': f"late {r['late_min']} min"} for r in late[:6]] + \
            [{'label': r['name_en'], 'value': 'absent'} for r in absent[:6]]
    return {'value': len(late) + len(absent), 'label': 'late or absent today', 'items': items[:10], 'link': '/attendance'}


def contracts_ending(c):
    from hajiri.employees.personal import contracts_ending as ending
    end = c['today'] + timedelta(days=30)
    prob = list(Employee.objects.for_company(c['cid']).filter(status=Employee.Status.ACTIVE, confirmed_on__isnull=True,
                                                              probation_end__range=(c['today'], end)).values('name_en', 'probation_end'))
    items = [{'label': x['name'], 'value': f"contract ends {x['date'][5:]}"} for x in ending(c['cid'])] + \
            [{'label': p['name_en'], 'value': f"probation ends {p['probation_end']:%m-%d}"} for p in prob]
    return {'value': len(items), 'label': 'contracts or probations ending in 30 days', 'items': items[:10], 'link': '/employees'}


def anniversaries(c):
    days = [c['today'] + timedelta(days=i) for i in range(8)]
    q = Q()
    for d in days:
        q |= Q(m=d.month, d=d.day)
    rows = list(Employee.objects.for_company(c['cid']).filter(status=Employee.Status.ACTIVE, join_date__lt=c['today'] - timedelta(days=300))
                .annotate(m=ExtractMonth('join_date'), d=ExtractDay('join_date')).filter(q).values('name_en', 'join_date'))
    return {'value': len(rows), 'label': 'work anniversaries this week', 'link': '/people',
            'items': [{'label': r['name_en'], 'value': f"{c['today'].year - r['join_date'].year} years"} for r in rows[:8]]}


def new_joiners(c):
    rows = list(Employee.objects.for_company(c['cid']).filter(join_date__gt=c['today'] - timedelta(days=30), join_date__lte=c['today'] + timedelta(days=30))
                .order_by('join_date').values('id', 'name_en', 'designation', 'join_date'))
    return {'value': len(rows), 'label': 'joined recently or joining soon', 'link': '/employees/onboarding',
            'items': [{'label': r['name_en'], 'value': f"{r['join_date']:%d %b}", 'link': f"/employees/{r['id']}"} for r in rows[:8]]}


def my_payslip(c):
    from hajiri.db.models import Payslip
    p = (Payslip.objects.for_company(c['cid']).filter(employee_id=c['user'].employee_id, published_at__isnull=False)
         .order_by('-run__period__bs_year', '-run__period__bs_month')
         .values('id', 'net', y=F('run__period__bs_year'), m=F('run__period__bs_month')).first())
    if not p:
        return {'value': '—', 'label': 'no payslip yet', 'link': '/me/payslips'}
    from hajiri.core.bsdate import bs_month_name
    return {'value': f"Rs {p['net']:,.0f}", 'label': f"take-home for {bs_month_name(p['y'], p['m'])} {p['y']}", 'link': f"/me/payslips/{p['id']}"}


def my_holidays(c):
    from hajiri.shifts.holiday_rules import holiday_map
    eid = str(c['user'].employee_id)
    m = holiday_map(c['cid'], None, c['today'], c['today'] + timedelta(days=90), employee_ids=[eid])
    rows = sorted(((d, h) for (e, d), hs in m.items() for h in hs if h.get('applies', True)), key=lambda x: x[0])
    seen, items = set(), []
    for d, h in rows:
        name = h.get('name_en') or h.get('name') or 'Holiday'
        if (d, name) in seen:
            continue
        seen.add((d, name))
        items.append({'label': name, 'value': d})
    return {'value': len(items), 'label': 'holidays in the next 90 days', 'items': items[:5], 'link': '/me/attendance'}


def my_goals(c):
    from hajiri.db.models import PerfGoal
    rows = list(PerfGoal.objects.for_company(c['cid']).filter(employee_id=c['user'].employee_id, status='active')
                .order_by('due_date').values('title', 'progress')[:6])
    avg = round(sum(float(r['progress']) for r in rows) / len(rows)) if rows else 0
    return {'value': f'{avg}%', 'label': f'average progress on {len(rows)} goals', 'link': '/me/growth',
            'items': [{'label': r['title'], 'value': f"{float(r['progress']):g}%"} for r in rows]}


def announcements(c):
    from hajiri.db.models import Announcement
    live = Q(expires_on__isnull=True) | Q(expires_on__gte=c['today'])
    rows = list(Announcement.objects.for_company(c['cid']).filter(live, deleted_at__isnull=True).order_by('-pinned', '-created_at')
                .values('title', 'created_at')[:5])
    return {'value': len(rows), 'label': 'latest notices', 'link': '/engage',
            'items': [{'label': r['title'], 'value': f"{r['created_at']:%d %b}"} for r in rows]}


CARDS: list[Card] = [
    Card('my_leave', 'My leave', 'How many leave days you have left.', 'Me', EVERYONE, my_leave, True),
    Card('my_month', 'My attendance this month', 'Days you worked, were absent or late this month.', 'Me', EVERYONE, my_month, True),
    Card('my_tasks', 'My tasks', 'Tasks given to you that are due soon.', 'Me', EVERYONE, my_tasks),
    Card('my_requests', 'My requests', 'Your leave and other requests still waiting.', 'Me', EVERYONE, my_requests, True),
    Card('approvals', 'Waiting for me', 'Requests you need to approve or reject.', 'Team', MANAGERS + ('payroll_admin', 'attendance_admin'), approvals),
    Card('team_today', "Who's in today", 'People present, late and absent today.', 'Team', MANAGERS + ('attendance_admin', 'executive'), team_today),
    Card('team_leave', 'Leave this week', 'Who is on approved leave in the next 7 days.', 'Team', MANAGERS, team_leave),
    Card('headcount', 'People', 'How many people work here, and who joined or left.', 'HR', HR + ('executive',), headcount),
    Card('probation', 'Probation ending', 'Probations that end in the next 30 days.', 'HR', HR, probation),
    Card('documents', 'Documents', 'Documents to check, and ones about to expire.', 'HR', HR, documents),
    Card('birthdays', 'Birthdays', 'Birthdays in the coming week.', 'HR', HR + ('manager',), birthdays),
    Card('hiring', 'Hiring', 'Open jobs and candidates in progress.', 'HR', HR + ('recruiter',), hiring),
    Card('payroll', 'Payroll', "Where this month's pay run is.", 'Pay', PAYROLL, payroll),
    Card('deposits', 'Tax and fund deposits', 'TDS, SSF and other deposits that are due.', 'Pay', PAYROLL, deposits),
    Card('people_cost', 'Salary cost', 'Total gross salary in the latest pay run.', 'Business', EXEC + ('payroll_admin',), people_cost),
    Card('attrition', 'People leaving', 'Share of people who left in the last year.', 'Business', EXEC, attrition),
    Card('attendance_rate', 'Attendance rate', 'Average attendance over the last 30 days.', 'Business', EXEC + ('attendance_admin',), attendance_rate),
    Card('my_payslip', 'My latest pay', 'Take-home pay on your latest payslip.', 'Me', EVERYONE, my_payslip, True),
    Card('my_holidays', 'Coming holidays', 'Holidays that apply to you.', 'Me', EVERYONE, my_holidays, True),
    Card('my_goals', 'My goals', 'How far along your goals are.', 'Me', EVERYONE, my_goals, True),
    Card('announcements', 'Notices', 'The latest company notices.', 'Me', EVERYONE, announcements),
    Card('on_leave_today', 'On leave today', 'Who is away today.', 'Team', MANAGERS + ('attendance_admin',), on_leave_today),
    Card('late_today', 'Late or absent today', 'Names of people late or absent today.', 'Team', MANAGERS + ('attendance_admin',), late_today),
    Card('daily_attendance', 'Attendance, last 30 days', 'Share of people present each day.', 'Team', EXEC + ('attendance_admin',), daily_attendance, wide=True),
    Card('contracts_ending', 'Contracts ending', 'Contracts and probations ending in the next 30 days.', 'HR', HR, contracts_ending),
    Card('anniversaries', 'Work anniversaries', 'Work anniversaries in the coming week.', 'HR', HR + ('manager',), anniversaries),
    Card('new_joiners', 'New joiners', 'People who joined lately or join soon.', 'HR', HR, new_joiners),
    Card('headcount_trend', 'Joiners and leavers', 'People joining and leaving each month.', 'HR', EXEC, headcount_trend, wide=True),
    Card('departments', 'People by department', 'How many people work in each department.', 'HR', EXEC, departments, wide=True),
    Card('gender', 'Gender mix', 'Women, men and others in the company.', 'HR', EXEC, gender),
    Card('attendance_trend', 'Absence and lateness', 'Absent and late days each month.', 'HR', EXEC, attendance_trend, wide=True),
    Card('overtime', 'Overtime', 'Overtime hours worked and approved each month.', 'Pay', EXEC + ('payroll_admin',), overtime, wide=True),
    Card('leave_types', 'Leave by type', 'Leave days taken this year, by type.', 'HR', EXEC, leave_types),
    Card('cost_trend', 'People cost', 'Salary plus employer contributions each month.', 'Business', ('hr', 'payroll_admin', 'executive'), cost_trend, wide=True),
]
BY_KEY = {c.key: c for c in CARDS}


def allowed(user: AuthUser) -> list[Card]:
    return [c for c in CARDS if (not c.roles or has_role(user, *c.roles)) and (not c.needs_employee or user.employee_id)]


def defaults(user: AuthUser) -> list[str]:
    """What each role sees before choosing: the everyday numbers first, then charts."""
    keys = [c.key for c in allowed(user)]
    pick: list[str] = []
    if has_role(user, 'hr'):
        pick += ['approvals', 'headcount', 'team_today', 'on_leave_today', 'late_today', 'probation', 'contracts_ending',
                 'documents', 'payroll', 'birthdays', 'new_joiners', 'hiring', 'daily_attendance', 'headcount_trend',
                 'departments', 'attendance_trend', 'cost_trend', 'leave_types']
    elif has_role(user, 'payroll_admin'):
        pick += ['payroll', 'deposits', 'people_cost', 'approvals', 'cost_trend', 'overtime']
    elif has_role(user, 'executive'):
        pick += ['headcount', 'attendance_rate', 'people_cost', 'attrition', 'team_today', 'daily_attendance', 'headcount_trend',
                 'departments', 'cost_trend', 'attendance_trend']
    elif has_role(user, 'manager'):
        pick += ['approvals', 'team_today', 'late_today', 'on_leave_today', 'team_leave', 'anniversaries']
    if user.employee_id:
        pick += ['my_leave', 'my_month', 'my_payslip', 'my_tasks', 'my_requests', 'my_holidays', 'my_goals', 'announcements']
    return [k for k in dict.fromkeys(pick) if k in keys]


def chosen(user: AuthUser) -> tuple[list[str], bool]:
    row = DashboardLayout.objects.for_company(company_id_of(user)).filter(user_id=user.id).values_list('widgets', flat=True).first()
    ok = {c.key for c in allowed(user)}
    if row is None:
        return defaults(user), False
    return [k for k in row if k in ok], True


def dashboard(user: AuthUser) -> dict:
    keys, custom = chosen(user)
    c = _ctx(user)
    data = {}
    for k in keys:
        try:
            data[k] = BY_KEY[k].compute(c)
        except Exception:  # noqa: BLE001 - one card's failure must not break the page
            log.exception('dashboard card %s failed', k)
            data[k] = {'error': True, 'label': 'could not load'}
    return {'available': [{'key': x.key, 'title': x.title, 'description': x.description, 'group': x.group, 'wide': x.wide}
                          for x in allowed(user)],
            'chosen': keys, 'customised': custom, 'cards': data}


def save(user: AuthUser, keys: list[str]) -> dict:
    ok = {c.key for c in allowed(user)}
    bad = [k for k in keys if k not in ok]
    if bad:
        raise BadRequestError('one of these cards is not available to you')
    keys = list(dict.fromkeys(keys))[:30]
    cid = company_id_of(user)
    with transaction.atomic():
        n = DashboardLayout.objects.for_company(cid).filter(user_id=user.id).update(widgets=keys, updated_at=Now())
        if not n:
            DashboardLayout.objects.create(user_id=user.id, company_id=cid, widgets=keys)
    return dashboard(user)


def reset(user: AuthUser) -> dict:
    DashboardLayout.objects.for_company(company_id_of(user)).filter(user_id=user.id).delete()
    return dashboard(user)

