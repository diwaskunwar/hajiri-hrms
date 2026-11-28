"""Insights in a real browser: my dashboard shows role cards that open their page, a person chooses their own cards,
and the activity log and scheduled reports pages open. Skipped without the web build or Chromium."""
import os
from pathlib import Path

import pytest

from hajiri.db.models import DashboardLayout
from tests.e2e.test_esign_browser import _sign_in, browser, new_page  # noqa: F401 (fixtures)
from tests.insights.test_insights import iw  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db(transaction=True)
os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')


def test_dashboard_cards_activity_and_schedules(live_server, new_page, iw):  # noqa: F811
    base = live_server.url
    shots = Path(os.environ.get('E2E_SHOTS', '/tmp'))
    errors = []
    page = new_page()
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, iw['hr'].email)
    page.goto(f'{base}/dashboard')
    people = page.locator('a.hj-stat', has_text='People')   # the overview's first number
    people.wait_for()
    page.wait_for_timeout(800)   # let the cards finish rising in
    page.screenshot(path=str(shots / 'insights-dashboard.png'))
    assert 'Could not load' not in page.inner_text('body')

    page.get_by_role('button', name='Choose cards').click()
    page.get_by_role('checkbox', name='Birthdays').uncheck()
    page.get_by_role('checkbox', name='Attendance rate').check()
    page.get_by_role('button', name='Save').click()
    page.get_by_text('Your dashboard is updated.').wait_for()
    keys = DashboardLayout.objects.get().widgets
    assert 'attendance_rate' in keys and 'birthdays' not in keys

    people.click()
    page.wait_for_url(lambda u: '/employees' in u)

    for path in ('/reports/activity', '/reports/scheduled'):
        page.goto(base + path)
        page.wait_for_load_state('networkidle')
        assert 'Something went wrong' not in page.inner_text('body'), path
    page.goto(f'{base}/reports/activity')
    page.get_by_text('Who changed what', exact=True).first.wait_for()
    page.screenshot(path=str(shots / 'insights-activity.png'), full_page=True)

    emp = new_page()
    emp.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(emp, base, iw['emp'].email)
    emp.goto(f'{base}/dashboard')
    emp.get_by_role('link', name='My leave').wait_for()
    assert errors == [], errors
