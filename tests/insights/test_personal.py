"""Per-person settings and the notification fixes: notifications say where they lead, push devices register, one
person's attendance rules override their shift's, the same grace can go on every shift, contracts set the status, and
every dashboard card loads for HR."""
from datetime import timedelta

import pytest

from hajiri.core.clock import npt_today
from hajiri.db.models import Employee, PushSubscription, Shift, ShiftAssignment
from hajiri.notifications.links import link_for
from tests.core.fixtures import bearer

pytestmark = pytest.mark.django_db


def _api(client, method, path, who, body=None):
    fn = getattr(client, method)
    if body is not None:
        return fn(f'/api/v1{path}', body, content_type='application/json', **bearer(who.token))
    return fn(f'/api/v1{path}', **bearer(who.token))


@pytest.fixture
def pw(demo, login_as):
    return {'c': demo['company_id'], 'hr': login_as(['hr']), 'emp': login_as(['employee'], employee_id=demo['sita'])}


def test_notification_links():
    assert link_for('leave.applied', {}, ['manager']) == '/approvals'
    assert link_for('leave.approved', {}, ['employee']) == '/me/leave'
    assert link_for('tasks.mention', {'taskId': 'abc'}) == '/tasks?open=abc'
    assert link_for('payslip.published', {'payslipId': 'p1'}) == '/me/payslips/p1'
    assert link_for('relations.grievance.new', {}, ['hr']) == '/relations'
    assert link_for('relations.grievance.decided', {}, ['employee']) == '/me/help/grievances'
    assert link_for('anything', {'link': '/jobs'}) == '/jobs'
    assert link_for('mystery.thing', {}) is None
    # Waiting for a decision: straight to that request on Approvals (it used to stay on the notifications list).
    assert link_for('leave_request.pending', {'instanceId': 'i1'}, ['manager']) == '/approvals?open=i1'
    assert link_for('regularisation_request.pending', {'instanceId': 'i2'}) == '/approvals?open=i2'
    assert link_for('workflow.sla', {'instanceId': 'i3'}, ['manager']) == '/approvals?open=i3'
    assert link_for('workflow.escalation', {}, ['hr']) == '/approvals'
    assert link_for('hiring.applied', {'jobId': 'j', 'applicationId': 'a'}, ['hr']) == '/hiring/pipeline?job=j&candidate=a'


def test_inbox_items_carry_links(client, pw):
    from hajiri.notifications.service import notify
    notify(company_id=pw['c'], user_id=pw['emp'].user_id, template='leave.approved', title='Leave approved', body='Enjoy')
    items = _api(client, 'get', '/notifications', pw['emp']).json()['notifications']
    assert items[0]['link'] == '/me/leave'


def test_push_device_registration(client, pw):
    k = _api(client, 'get', '/push', pw['emp']).json()
    assert len(k['publicKey']) > 80 and k['devices'] == 0
    sub = {'endpoint': 'https://push.example.test/abc', 'keys': {'p256dh': 'BKey', 'auth': 'secret'}}
    assert _api(client, 'post', '/push', pw['emp'], sub).json()['devices'] == 1
    assert _api(client, 'get', '/push', pw['emp']).json()['publicKey'] == k['publicKey']      # made once
    # A device on file makes every notification go out as push too.
    from hajiri.db.models import NotificationOutbox
    from hajiri.notifications.service import notify
    notify(company_id=pw['c'], user_id=pw['emp'].user_id, template='leave.approved', title='t', body='b')
    assert NotificationOutbox.objects.filter(user_id=pw['emp'].user_id, channel='push').exists()
    assert _api(client, 'delete', '/push', pw['emp'], {'endpoint': sub['endpoint']}).json()['devices'] == 0
    assert not PushSubscription.objects.exists()


def test_personal_attendance_rules_override_the_shift(client, pw, demo):
    from hajiri.attendance import repo
    shift = Shift.objects.filter(company_id=pw['c']).first()
    Shift.objects.filter(pk=shift.pk).update(grace_in_min=15)
    d = _api(client, 'get', f"/employees/{demo['sita']}/attendance-rule", pw['hr']).json()
    grace = next(r for r in d['rules'] if r['key'] == 'graceInMin')
    assert grace['company'] == 15 and grace['own'] is None
    r = _api(client, 'put', f"/employees/{demo['sita']}/attendance-rule", pw['hr'], {'graceInMin': 5, 'note': 'Opens the store'})
    assert r.status_code == 200, r.content
    assert next(x for x in r.json()['rules'] if x['key'] == 'graceInMin')['own'] == 5
    own = repo.personal_rules(pw['c'], [demo['sita'], demo['ram']])
    assert own == {demo['sita']: {'grace_in_min': 5}}
    base = repo.get_shift(str(shift.pk))
    assert repo.with_rule(base, own[demo['sita']]).grace_in_min == 5 and base.grace_in_min == 15
    assert _api(client, 'put', f"/employees/{demo['sita']}/attendance-rule", pw['hr'], {'graceInMin': 999}).status_code == 400
    assert _api(client, 'put', f"/employees/{demo['sita']}/attendance-rule", pw['emp'], {'graceInMin': 1}).status_code == 403
    # Back to the company rules.
    _api(client, 'put', f"/employees/{demo['sita']}/attendance-rule", pw['hr'], {})
    assert repo.personal_rules(pw['c'], [demo['sita']]) == {}


def test_same_grace_on_every_shift(client, pw):
    r = _api(client, 'put', '/shifts/grace-all', pw['hr'], {'graceInMin': 10, 'graceOutMin': 5})
    assert r.status_code == 200 and r.json()['shifts'] >= 1
    assert set(Shift.objects.filter(company_id=pw['c']).values_list('grace_in_min', 'grace_out_min')) == {(10, 5)}


def test_contracts_set_status(client, pw, demo):
    today = npt_today()
    body = {'kind': 'probation', 'startDate': (today - timedelta(days=30)).isoformat(), 'endDate': (today + timedelta(days=60)).isoformat()}
    r = _api(client, 'post', f"/employees/{demo['sita']}/contracts", pw['hr'], body)
    assert r.status_code == 201, r.content
    assert r.json()['status']['key'] == 'probation'
    assert Employee.objects.get(pk=demo['sita']).probation_end == today + timedelta(days=60)
    too_long = {**body, 'endDate': (today + timedelta(days=300)).isoformat()}
    assert _api(client, 'post', f"/employees/{demo['sita']}/contracts", pw['hr'], too_long).status_code == 400
    fixed = {'kind': 'fixed_term', 'startDate': (today + timedelta(days=61)).isoformat(), 'endDate': (today + timedelta(days=400)).isoformat()}
    d = _api(client, 'post', f"/employees/{demo['sita']}/contracts", pw['hr'], fixed).json()
    assert d['status']['key'] == 'contract' and len(d['contracts']) == 2
    assert Employee.objects.get(pk=demo['sita']).contract_end == today + timedelta(days=400)
    # The person sees their own; others' are HR only.
    assert _api(client, 'get', f"/employees/{demo['sita']}/contracts", pw['emp']).status_code == 200
    assert _api(client, 'get', f"/employees/{demo['ram']}/contracts", pw['emp']).status_code == 403


def test_every_dashboard_card_loads_for_hr(client, pw):
    every = [a['key'] for a in _api(client, 'get', '/dashboard/cards', pw['hr']).json()['available']]
    d = _api(client, 'put', '/dashboard/cards', pw['hr'], {'cards': every}).json()
    broken = {k: v for k, v in d['cards'].items() if v.get('error')}
    assert broken == {}
    assert 'chart' in d['cards']['headcount_trend'] and d['cards']['departments']['chart']['type'] == 'donut'
    emp = _api(client, 'get', '/dashboard/cards', pw['emp']).json()
    keys = [a['key'] for a in emp['available']]
    d = _api(client, 'put', '/dashboard/cards', pw['emp'], {'cards': keys}).json()
    assert {k: v for k, v in d['cards'].items() if v.get('error')} == {}
    _ = ShiftAssignment
