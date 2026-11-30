"""Positions in the browser: make positions from current staff, add a vacant one, start a hiring request for it from
the list (the request form picks the position), and set the department's headcount plan. Skipped without the web build
or Chromium."""
import os

import pytest

from hajiri.core.clock import npt_today
from hajiri.db.models import EmployeeAssignment, HiringRequisition, OrgUnit, Position
from tests.e2e.test_esign_browser import _sign_in, browser, new_page  # noqa: F401 (fixtures)
from tests.phase6.test_preferences_workweek import pw  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db(transaction=True)
os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')


def test_positions_vacancy_hiring_and_plan(live_server, new_page, pw):  # noqa: F811
    d = pw['d']
    ops = OrgUnit.objects.create(company_id=d['company_id'], kind='department', code='OPS', name_en='Operations')
    EmployeeAssignment.objects.filter(employee_id__in=[d['sita'], d['ram']], valid__contains=npt_today()).update(org_unit_id=ops.id)
    base = live_server.url
    shots = os.environ.get('E2E_SHOTS', '/tmp')
    errors = []
    page = new_page()
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.set_viewport_size({'width': 1366, 'height': 800})
    _sign_in(page, base, pw['hr'].email)
    page.goto(base + '/jobs/positions')

    # From current staff
    page.get_by_role('button', name='Make positions for', exact=False).click()
    page.get_by_role('button', name='Make positions', exact=True).click()
    page.get_by_text('positions made', exact=False).first.wait_for()
    assert Position.objects.filter(company_id=d['company_id']).count() == 2

    # A new vacant position in Operations
    page.get_by_role('button', name='Add position').click()
    dialog = page.get_by_role('dialog')
    dialog.get_by_role('textbox', name='Title').fill('Site engineer')
    dialog.get_by_role('textbox', name='Department').or_(dialog.get_by_role('combobox', name='Department')).first.click()
    page.get_by_role('option', name='Operations').click()
    dialog.get_by_role('button', name='Save').click()
    page.get_by_text('Site engineer').wait_for()
    seat = Position.objects.get(company_id=d['company_id'], title='Site engineer')
    assert seat.org_unit_id == ops.id and seat.holder_id is None
    assert page.locator('.hj-hero').evaluate('el => el.scrollTop === 0 && el.scrollLeft === 0')   # the board never scrolls itself
    page.screenshot(path=f'{shots}/positions.png')

    # Hire for it: the request form opens with the position picked
    page.get_by_role('link', name='Hire').first.click()
    page.wait_for_url('**/hiring/requisitions**')
    drawer = page.get_by_role('dialog')
    drawer.get_by_label('Why is this needed?').fill('The new site needs its own engineer from next month.')
    drawer.get_by_role('button', name='Send request').click()
    page.get_by_text('Request sent', exact=False).first.wait_for()
    assert HiringRequisition.objects.get(company_id=d['company_id']).position_id == seat.id

    # The plan for Operations
    page.goto(base + '/jobs/headcount')
    page.get_by_role('button', name='Set the plan for Operations').click()
    plan = page.get_by_role('dialog')
    plan.get_by_label('Planned headcount').fill('2')
    plan.get_by_role('button', name='Save').click()
    page.get_by_text('over plan').wait_for()                     # 3 positions against a plan of 2
    page.screenshot(path=f'{shots}/headcount-plan.png')
    assert errors == [], errors
