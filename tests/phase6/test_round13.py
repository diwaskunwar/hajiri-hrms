"""Round 13: stuck approvals and moving them, notices that clear once decided, fixes left this month, team clash in the
leave preview, clock-in/out reminders and contract/probation reminders."""
from datetime import date, datetime, time, timedelta

import pytest
from django.db.backends.postgresql.psycopg_any import DateRange

from hajiri.core.clock import NPT, npt_today
from hajiri.db.models import (Employee, EmployeeAssignment, LeaveRequest, LeaveType, NotificationOutbox, Shift, ShiftAssignment,
                              WorkflowInstance)
from tests.core.fixtures import bearer

pytestmark = pytest.mark.django_db


@pytest.fixture
def r13(demo, login_as):
    return {'d': demo, 'hr': login_as(['hr']), 'emp': login_as(['employee'], employee_id=demo['sita']),
            'mgr': login_as(['manager'])}


def _call(client, method, path, who, body=None):
    fn = getattr(client, method)
    if body is not None:
        return fn(f'/api/v1{path}', body, content_type='application/json', **bearer(who.token))
    return fn(f'/api/v1{path}', **bearer(who.token))


def _ask_fix(client, r13):
    yesterday = (npt_today() - timedelta(days=1)).isoformat()
    r = _call(client, 'post', '/regularisation', r13['emp'], {'localDate': yesterday, 'kind': 'missed_punch', 'reason': 'Forgot to clock out',
                                                                 'punchTime': f'{yesterday}T18:00:00+05:45', 'punchDirection': 'out'})
    assert r.status_code == 201, r.content
    return WorkflowInstance.objects.get(object_id=r.json()['id'])


def test_fixes_left_this_month(client, r13):
    before = _call(client, 'get', '/regularisation', r13['emp']).json()['limits']
    assert before['monthlyCap'] == 5 and before['left'] == 5 - before['used']
    _ask_fix(client, r13)
    after = _call(client, 'get', '/regularisation', r13['emp']).json()['limits']
    assert after['used'] == before['used'] + 1 and after['left'] == before['left'] - 1


def test_notices_clear_once_decided(client, r13):
    inst = _ask_fix(client, r13)
    pending = NotificationOutbox.objects.filter(template__endswith='.pending', payload__instanceId=str(inst.id))
    assert pending.filter(read_at__isnull=True).exists()
    r = _call(client, 'post', f'/workflow/{inst.id}/approve', r13['hr'], {'reason': 'ok'})
    assert r.status_code == 200, r.content
    assert not pending.filter(read_at__isnull=True).exists()


def test_stuck_approvals_can_be_moved(client, r13):
    inst = _ask_fix(client, r13)
    WorkflowInstance.objects.filter(pk=inst.id).update(created_at=datetime.now(NPT) - timedelta(days=3))
    items = _call(client, 'get', '/workflow/stuck', r13['hr']).json()['items']
    item = next(i for i in items if i['instanceId'] == str(inst.id))
    assert item['waitingHours'] >= 70 and item['waitingOn']
    assert item['employee']['nameEn'] == Employee.objects.get(pk=r13['d']['sita']).name_en   # who asked, by name
    assert isinstance(item['canDecide'], bool)
    assert _call(client, 'get', '/workflow/stuck', r13['emp']).status_code == 403
    assert _call(client, 'post', f'/workflow/{inst.id}/reassign', r13['hr'], {'userId': r13['emp'].user_id, 'reason': 'test'}).status_code == 400
    r = _call(client, 'post', f'/workflow/{inst.id}/reassign', r13['hr'], {'userId': r13['mgr'].user_id, 'reason': 'Manager away'})
    assert r.status_code == 200, r.content
    inbox = _call(client, 'get', '/workflow/inbox', r13['mgr']).json()['items']
    assert any(i['instanceId'] == str(inst.id) for i in inbox)          # the new person can decide it now


def test_team_clash_in_leave_preview(r13):
    from hajiri.leave.services import team_off
    d = r13['d']
    today = npt_today()
    EmployeeAssignment.objects.filter(employee_id__in=[d['sita'], d['ram']], valid__contains=today).update(manager_id=None)
    boss = Employee.objects.create(company_id=d['company_id'], emp_code='R13-B', name_en='Boss')
    EmployeeAssignment.objects.filter(employee_id__in=[d['sita'], d['ram']], valid__contains=today).update(manager_id=boss.id)
    lt = LeaveType.objects.create(company_id=d['company_id'], code='R13', name_en='Test leave')
    start = today + timedelta(days=10)
    LeaveRequest.objects.create(employee_id=d['ram'], leave_type=lt, from_date=start, to_date=start + timedelta(days=1),
                                days_requested=2, status='approved')
    ram = Employee.objects.get(pk=d['ram']).name_en
    assert team_off(d['company_id'], d['sita'], start.isoformat(), start.isoformat()) == [ram]
    assert team_off(d['company_id'], d['sita'], (start + timedelta(days=5)).isoformat(), (start + timedelta(days=6)).isoformat()) == []


def test_clock_in_reminder_once(r13):
    from hajiri.attendance.reminders import IN, remind_company
    d = r13['d']
    today = datetime.now(NPT).date()
    Employee.objects.filter(pk=d['sita']).update(weekly_off_days=[])
    shift = Shift.objects.get(pk=d['shift_id'])
    ShiftAssignment.objects.filter(employee_id=d['sita']).delete()
    ShiftAssignment.objects.create(employee_id=d['sita'], shift=shift, valid=DateRange(today - timedelta(days=1), None))
    now = datetime.combine(today, shift.start_time, tzinfo=NPT) + timedelta(minutes=20)
    first = remind_company(d['company_id'], now)
    assert first['in'] >= 1
    assert NotificationOutbox.objects.filter(template=IN, user_id=r13['emp'].user_id).count() == 1
    remind_company(d['company_id'], now + timedelta(minutes=5))
    assert NotificationOutbox.objects.filter(template=IN, user_id=r13['emp'].user_id).count() == 1   # once a day


def test_contract_ending_reminder(r13):
    from hajiri.employees.jobs import TEMPLATE, remind_endings
    d = r13['d']
    Employee.objects.filter(pk=d['sita']).update(contract_end=npt_today() + timedelta(days=30))
    assert remind_endings(d['company_id']) >= 1
    n = NotificationOutbox.objects.filter(template=TEMPLATE).count()
    remind_endings(d['company_id'])
    assert NotificationOutbox.objects.filter(template=TEMPLATE).count() == n                         # not twice


def test_offline_clock_in_keeps_phone_time(client, r13):
    from datetime import timezone
    from hajiri.db.models import PunchEvent
    hour_ago = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(microsecond=0)
    body = {'direction': 'in', 'clientTime': hour_ago.isoformat().replace('+00:00', 'Z'), 'idempotencyKey': 'offline-test-1',
            'source': 'web', 'offline': True}
    r = _call(client, 'post', '/punch', r13['emp'], body)
    assert r.status_code in (200, 201), r.content
    assert 'Offline' in r.json()['flags']
    p = PunchEvent.objects.get(raw__clientTime=body['clientTime'])
    assert abs((p.punched_at - hour_ago).total_seconds()) < 2
    again = _call(client, 'post', '/punch', r13['emp'], body)
    assert again.json()['duplicate'] is True
    old = {**body, 'idempotencyKey': 'offline-test-2',
           'clientTime': (datetime.now(timezone.utc) - timedelta(days=4)).isoformat().replace('+00:00', 'Z')}
    assert _call(client, 'post', '/punch', r13['emp'], old).status_code == 400


def test_dashboard_overview(client, r13):
    from hajiri.core.clock import npt_today
    r = _call(client, 'get', '/dashboard/overview?range=this_week', r13['hr'])
    assert r.status_code == 200, r.content
    o = r.json()
    sunday = npt_today() - timedelta(days=(npt_today().weekday() + 1) % 7)
    assert o['from'] == sunday.isoformat() and o['to'] == npt_today().isoformat() and len(o['attendance']) == o['days']
    assert [k['key'] for k in o['kpis']] == ['rate', 'late', 'leave', 'overtime']
    assert set(o['today']) == {'expected', 'onTime', 'late', 'leave', 'absent', 'notIn'} and len(o['headcount']) == 6
    assert o['people']['count'] >= 1 and o['waiting'] is not None
    last = _call(client, 'get', '/dashboard/overview?range=last_month', r13['hr']).json()
    assert last['to'] < npt_today().isoformat() and last['days'] >= 29
    custom = _call(client, 'get', f'/dashboard/overview?range=custom&from={(npt_today() - timedelta(days=9)).isoformat()}&to={npt_today().isoformat()}', r13['hr'])
    assert custom.json()['days'] == 10
    assert _call(client, 'get', '/dashboard/overview?range=custom&from=2026-01-10&to=2025-01-01', r13['hr']).status_code == 400
    assert _call(client, 'get', '/dashboard/overview', r13['emp']).status_code == 403


def test_every_worker_job_takes_the_time():
    """The worker calls every periodic and daily job with the current time: a job without that argument fails every
    run (clockReminders did)."""
    import inspect

    from django.apps import apps  # noqa: F401  (apps loaded: every module's jobs are registered)

    from hajiri.worker import registry
    jobs = registry.periodic_jobs() + (registry.daily_jobs() if hasattr(registry, 'daily_jobs') else [])
    assert jobs
    for j in jobs:
        sig = inspect.signature(j.fn)
        try:
            sig.bind(object())
        except TypeError:
            raise AssertionError(f'worker job {j.name} must take the time as one argument') from None
