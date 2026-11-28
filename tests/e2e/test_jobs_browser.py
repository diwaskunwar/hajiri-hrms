"""Job architecture screens in a real browser against the built web app: every jobs page opens without a script
error, HR writes and publishes a job description that the employee acknowledges with their password, and a merit cycle
is built, submitted, approved by a second HR user and applied. Skipped without the web build or Chromium (as
test_esign_browser)."""
import os
from pathlib import Path

import pytest

from hajiri.db.models import JdAcknowledgement, MeritCycle, SalaryAssignment
from tests.core.fixtures import PW
from tests.e2e.test_esign_browser import _sign_in, browser, new_page  # noqa: F401 (fixtures)
from tests.jobs.test_jobs import jw  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db(transaction=True)
os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')

PAGES = ['/jobs', '/jobs/designations', '/jobs/descriptions', '/jobs/merit', '/jobs/pay-bands', '/payroll']


def test_jobs_pages_and_flows(live_server, new_page, jw, demo):  # noqa: F811
    base = live_server.url
    shots = Path(os.environ.get('E2E_SHOTS', '/tmp'))
    page = new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, jw['hr'].email)
    for path in PAGES:
        page.goto(base + path)
        page.wait_for_load_state('networkidle')
        assert 'Something went wrong' not in page.inner_text('body'), path
    assert errors == [], errors

    # Grades: add G5 with a band, then place the Engineer designation in it.
    page.goto(f'{base}/jobs')
    page.get_by_role('button', name='Add grade').click()
    dlg = page.get_by_role('dialog')
    dlg.get_by_role('textbox', name='Code').fill('G5')
    dlg.get_by_role('textbox', name='Name').fill('Grade 5')
    dlg.get_by_role('textbox', name='Minimum').fill('40000')
    dlg.get_by_role('textbox', name='Maximum').fill('60000')
    dlg.get_by_role('button', name='Save').click()
    page.get_by_text('Rs 50,000').wait_for()
    page.goto(f'{base}/jobs/designations')
    page.get_by_role('combobox', name='Grade of Engineer').click()
    page.get_by_role('option', name='G5 Grade 5').click()
    page.get_by_text('Engineer updated.').wait_for()
    page.screenshot(path=str(shots / 'jobs-designations.png'), full_page=True)

    # Job description: draft, fill, publish.
    page.goto(f'{base}/jobs/descriptions')
    page.get_by_role('button', name='New job description').click()
    page.get_by_role('dialog').get_by_role('combobox', name='Designation').click()
    page.get_by_role('option', name='Engineer').click()
    page.get_by_role('button', name='Create draft').click()
    page.get_by_role('textbox', name='Responsibilities 1').fill('Keep line 2 running')
    page.get_by_role('textbox', name='Requirements 1').fill('Diploma in mechanical engineering')
    page.get_by_role('button', name='Publish').click()
    page.get_by_text('Published. Holders are asked to acknowledge it.').wait_for()
    page.screenshot(path=str(shots / 'jobs-jd.png'), full_page=True)

    # The employee acknowledges it.
    emp = new_page()
    emp.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(emp, base, jw['emp'].email)
    emp.goto(f'{base}/me/profile/job')
    emp.get_by_text('Keep line 2 running').wait_for()
    emp.get_by_role('button', name='Acknowledge').click()
    emp.get_by_role('textbox', name='Your full name').fill('Sita Sharma')
    emp.get_by_label('Your password').fill(PW)
    emp.get_by_role('button', name='I acknowledge').click()
    emp.get_by_text('You acknowledged this version').wait_for()
    assert JdAcknowledgement.objects.count() == 1
    emp.screenshot(path=str(shots / 'jobs-my-jd.png'), full_page=True)

    # Merit cycle: create, build, submit.
    page.goto(f'{base}/jobs/merit')
    page.get_by_role('button', name='New merit cycle').click()
    page.get_by_role('textbox', name='Name').fill('Increments 2083')
    page.get_by_role('textbox', name='Effective from').fill('2026-07-17')
    page.get_by_role('button', name='Create', exact=True).click()
    page.get_by_role('button', name='Build proposals').click()
    page.get_by_text('Proposals built from the matrix.').wait_for()
    page.get_by_role('textbox', name='Increase for Ram Thapa').fill('4')
    page.get_by_role('textbox', name='Increase for Ram Thapa').press('Enter')
    page.get_by_text('Rs 31,200').wait_for()
    page.get_by_role('button', name='Submit for approval').click()
    page.get_by_text('Sent for approval.').wait_for()
    page.screenshot(path=str(shots / 'jobs-merit.png'), full_page=True)
    cycle = MeritCycle.objects.get()

    # A second HR user approves and applies it.
    other = new_page()
    _sign_in(other, base, jw['hr2'].email)
    other.goto(f'{base}/jobs/merit/{cycle.pk}')
    other.get_by_role('button', name='Approve').click()
    other.get_by_role('button', name='Apply the new salaries').click()
    other.get_by_text('Salaries revised.').wait_for()
    assert SalaryAssignment.objects.get(employee_id=demo['ram'], valid__upper_inf=True).base_amounts['BASIC'] == '31200.00'
    assert errors == [], errors
