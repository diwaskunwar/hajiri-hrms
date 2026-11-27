"""Finance screens in a real browser against the built web app: every finance page opens without a script error, HR
generates journal vouchers, makes a bank file that a second HR person approves, records a TDS deposit, and the action
inbox on the overview lists what is waiting. Skipped without the web build or Chromium (as test_esign_browser)."""
import os
from pathlib import Path

import pytest

from hajiri.db.models import BankFile, JournalEntry, StatutoryDeposit
from tests.e2e.test_esign_browser import _sign_in, browser, new_page  # noqa: F401 (fixtures)
from tests.finance.test_finance import world  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db(transaction=True)
os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')

PAGES = ['/finance', '/finance/journals', '/finance/bank-files', '/finance/contractors', '/finance/accounts',
         '/finance/cost-centres', '/overview']


def test_finance_pages_and_flows(live_server, new_page, world):  # noqa: F811
    base = live_server.url
    shots = Path(os.environ.get('E2E_SHOTS', '/tmp'))
    page = new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, world['hr'].email)

    for path in PAGES:
        page.goto(base + path)
        page.wait_for_load_state('networkidle')
        assert 'Something went wrong' not in page.inner_text('body'), path
    assert errors == [], errors

    # Journals: generate from the locked run.
    page.goto(f'{base}/finance/journals')
    page.get_by_role('button', name='Generate vouchers').click()
    page.get_by_text('Payroll Mangsir 2083').wait_for()
    assert JournalEntry.objects.filter(source_kind='payroll_accrual').count() == 1
    page.screenshot(path=str(shots / 'finance-journals.png'), full_page=True)

    # Bank file: HR makes it...
    page.goto(f'{base}/finance/bank-files')
    page.get_by_role('textbox', name='Locked pay run').or_(page.get_by_role('combobox', name='Locked pay run')).first.click()
    page.get_by_role('option').first.click()
    page.get_by_role('button', name='Make file').click()
    page.get_by_text('1 payments').wait_for()
    page.get_by_text('No bank account on record').wait_for()
    page.screenshot(path=str(shots / 'finance-bank.png'), full_page=True)
    f = BankFile.objects.get()
    assert f.status == 'pending'

    # ...and a second HR person approves it.
    other = new_page()
    _sign_in(other, base, world['hr2'].email)
    other.goto(f'{base}/finance/bank-files')
    other.get_by_role('button', name='Approve').click()
    other.get_by_role('button', name='Download').wait_for()
    f.refresh_from_db()
    assert f.status == 'approved'

    # Statutory: record the TDS deposit for Mangsir.
    page.goto(f'{base}/finance')
    row = page.get_by_role('row').filter(has_text='Mangsir 2083')
    row.get_by_role('button', name='Deposit').click()
    page.get_by_role('textbox', name='Reference').fill('IRD-778')
    page.get_by_role('button', name='Record deposit').click()
    page.get_by_text('IRD-778').wait_for()
    assert StatutoryDeposit.objects.get().kind == 'tds'
    page.screenshot(path=str(shots / 'finance-statutory.png'), full_page=True)

    # The overview's inbox lists what is still waiting (vouchers are generated; SSF is still to deposit).
    page.goto(f'{base}/overview')
    page.get_by_text('Needs your attention').wait_for()
    page.screenshot(path=str(shots / 'finance-overview.png'))
    assert errors == [], errors
