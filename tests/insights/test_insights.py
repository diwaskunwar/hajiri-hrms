"""Insights over the API: the customisable dashboard (cards by role, choosing and resetting, drill-down links), the
activity log in plain words, and scheduled reports (set up, run, delivered to recipients)."""
import pytest

from hajiri.core.clock import npt_today
from hajiri.db.models import NotificationOutbox, ReportSchedule
from tests.core.fixtures import bearer

pytestmark = pytest.mark.django_db


def _api(client, method, path, who, body=None):
    fn = getattr(client, method)
    if body is not None:
        return fn(f'/api/v1{path}', body, content_type='application/json', **bearer(who.token))
    return fn(f'/api/v1{path}', **bearer(who.token))


@pytest.fixture
def iw(demo, login_as):
    return {'hr': login_as(['hr']), 'emp': login_as(['employee'], employee_id=demo['sita']),
            'mgr': login_as(['manager'], employee_id=demo['ram'])}


def test_dashboard_cards_by_role_choose_and_reset(client, iw):
    d = _api(client, 'get', '/dashboard/cards', iw['emp']).json()
    assert d['chosen'][:3] == ['my_leave', 'my_month', 'my_payslip'] and d['customised'] is False
    assert {'headcount', 'payroll'}.isdisjoint({a['key'] for a in d['available']})      # not offered to employees
    assert all(not c.get('error') for c in d['cards'].values()), d['cards']
    assert d['cards']['my_tasks']['link'] == '/tasks'
    assert _api(client, 'put', '/dashboard/cards', iw['emp'], {'cards': ['headcount']}).status_code == 400
    d = _api(client, 'put', '/dashboard/cards', iw['emp'], {'cards': ['my_tasks', 'my_leave']}).json()
    assert d['chosen'] == ['my_tasks', 'my_leave'] and d['customised'] is True
    assert _api(client, 'delete', '/dashboard/cards', iw['emp']).json()['customised'] is False

    h = _api(client, 'get', '/dashboard/cards', iw['hr']).json()
    assert 'headcount' in h['chosen'] and 'payroll' in h['chosen']
    assert all(not c.get('error') for c in h['cards'].values()), h['cards']
    assert h['cards']['headcount']['value'] == 2
    every = [a['key'] for a in h['available']]
    h = _api(client, 'put', '/dashboard/cards', iw['hr'], {'cards': every}).json()
    assert all(not c.get('error') for c in h['cards'].values()), {k: v for k, v in h['cards'].items() if v.get('error')}
    m = _api(client, 'get', '/dashboard/cards', iw['mgr']).json()
    assert 'approvals' in m['chosen'] and all(not c.get('error') for c in m['cards'].values()), m['cards']


def test_activity_log_in_plain_words(client, iw):
    _api(client, 'post', '/jobs/families', iw['hr'], {'code': 'PROD', 'nameEn': 'Production'})
    d = _api(client, 'get', '/dashboard/activity', iw['hr']).json()
    texts = [i['text'] for i in d['items']]
    assert any(t.endswith('added a job family') for t in texts), texts
    assert _api(client, 'get', '/dashboard/activity?area=pay', iw['hr']).json()['items'] == []
    assert _api(client, 'get', '/dashboard/activity', iw['emp']).status_code == 403


def test_scheduled_report_runs_and_notifies(client, iw):
    rep = _api(client, 'post', '/reports/adhoc/saved', iw['hr'],
               {'name': 'Headcount list', 'definition': {'dataset': 'employees', 'columns': ['emp_code', 'name']}})
    assert rep.status_code in (200, 201), rep.content
    rid = rep.json().get('report', rep.json())['id']
    bad = _api(client, 'post', '/reports/schedules', iw['hr'], {'reportId': rid, 'frequency': 'weekly',
                                                               'recipients': [str(iw['hr'].user_id)]})
    assert bad.status_code == 400                                          # which weekday?
    r = _api(client, 'post', '/reports/schedules', iw['hr'], {'reportId': rid, 'frequency': 'monthly', 'dayOfMonth': 1,
                                                             'recipients': [str(iw['hr'].user_id), str(iw['emp'].user_id)]})
    assert r.status_code == 201, r.content
    s = r.json()['schedules'][0]
    assert s['when'] == 'Every month on day 1' and s['nextRunOn'] >= npt_today().isoformat()
    run = _api(client, 'post', f"/reports/schedules/{s['id']}/run", iw['hr']).json()
    assert run['sent'] is True and run['schedules'][0]['hasFile'] and run['schedules'][0]['lastError'] is None
    assert NotificationOutbox.objects.filter(template='reports.scheduled', user_id=iw['emp'].user_id).exists()
    f = _api(client, 'get', f"/reports/schedules/{s['id']}/file", iw['emp'])
    assert f.status_code == 200 and b'Sita Sharma' in f.content
    # Due schedules run from the worker.
    from hajiri.reports.schedules import run_due
    ReportSchedule.objects.update(next_run_on=npt_today())
    assert run_due() == {'due': 1, 'sent': 1}
    assert _api(client, 'get', '/reports/schedules', iw['emp']).status_code == 403


def test_ready_made_reports_can_be_scheduled(client, iw):
    from hajiri.reports.builtin import BUILTIN, query_for
    listing = _api(client, 'get', '/reports/schedules', iw['hr']).json()
    assert {o['value'] for o in listing['readyMade']} == set(BUILTIN)
    to = [str(iw['hr'].user_id)]
    assert _api(client, 'post', '/reports/schedules', iw['hr'], {'builtin': 'attendance:nope', 'frequency': 'daily',
                                                                'recipients': to}).status_code == 404
    assert _api(client, 'post', '/reports/schedules', iw['hr'], {'frequency': 'daily', 'recipients': to}).status_code == 400
    # Every ready-made report runs and leaves a file (the dates are filled in from the rhythm).
    for key in BUILTIN:
        r = _api(client, 'post', '/reports/schedules', iw['hr'], {'builtin': key, 'frequency': 'weekly', 'weekday': 1,
                                                                 'recipients': to + [str(iw['emp'].user_id)]})
        assert r.status_code == 201, (key, r.content)
        s = next(x for x in r.json()['schedules'] if x['builtin'] == key)
        assert s['readyMade'] and s['report'] == BUILTIN[key][0] and s['reportId'] is None
        run = _api(client, 'post', f"/reports/schedules/{s['id']}/run", iw['hr']).json()
        row = next(x for x in run['schedules'] if x['id'] == s['id'])
        assert run['sent'] is True and row['hasFile'] and row['lastError'] is None, (key, row)
    daily = next(x for x in run['schedules'] if x['builtin'] == 'attendance:daily')
    f = _api(client, 'get', f"/reports/schedules/{daily['id']}/file", iw['emp'])
    assert f.status_code == 200 and f.content
    mine = _api(client, 'get', '/reports/schedules/mine', iw['emp']).json()['reports']
    assert any(m['name'] == 'Daily attendance' for m in mine)
    # Dates follow the rhythm.
    from datetime import date
    assert query_for('attendance:ot', 'weekly', date(2026, 11, 30)) == {'from': '2026-11-23', 'to': '2026-11-29'}
    assert query_for('attendance:daily', 'monthly', date(2026, 11, 30)) == {'date': '2026-11-29'}


def test_monthly_schedule_on_the_last_day(client, iw):
    from datetime import date
    from hajiri.reports.schedules import describe, next_date
    assert next_date('monthly', None, 0, date(2026, 2, 10)) == date(2026, 2, 28)
    assert next_date('monthly', None, 0, date(2026, 2, 28)) == date(2026, 3, 31)
    assert describe('monthly', None, 0) == 'Every month on the last day'
    r = _api(client, 'post', '/reports/schedules', iw['hr'], {'builtin': 'people:statistics', 'frequency': 'monthly', 'dayOfMonth': 0,
                                                             'recipients': [str(iw['hr'].user_id)]})
    assert r.status_code == 201, r.content
    assert r.json()['schedules'][0]['when'] == 'Every month on the last day'
