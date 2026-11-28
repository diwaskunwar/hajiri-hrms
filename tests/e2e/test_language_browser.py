"""Language in a real browser: HR renames a menu label, a person switches the whole app to Nepali and back to English
from the account menu, and nothing breaks. Skipped without the web build or Chromium."""
import os

import pytest

from tests.e2e.test_esign_browser import _sign_in, browser, new_page  # noqa: F401 (fixtures)
from tests.phase6.test_language import lw  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db(transaction=True)
os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')


def test_wording_and_nepali_switch(live_server, new_page, lw):  # noqa: F811
    base = live_server.url
    errors = []
    page = new_page()
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, lw['hr'].email)

    page.goto(f'{base}/settings/language')
    page.get_by_placeholder('Search for a word, e.g. Leave').fill('People')
    page.get_by_role('textbox', name='English wording for People', exact=True).fill('Our team')
    page.get_by_role('button', name='Save', exact=True).click()
    page.locator('nav').get_by_text('Our team', exact=True).wait_for()

    page.goto(f'{base}/dashboard')
    page.get_by_role('button', name='Account menu').click()
    page.get_by_role('menu').get_by_text('नेपाली', exact=True).click()
    page.get_by_text('लगआउट गर्नुहोस्', exact=True).wait_for()
    page.locator('nav').get_by_text('कर्मचारीहरू', exact=True).first.wait_for()
    assert page.evaluate('document.documentElement.lang') == 'ne'

    page.get_by_role('menu').get_by_text('English', exact=True).click()
    page.get_by_text('Sign out', exact=True).wait_for()
    page.locator('nav').get_by_text('Our team', exact=True).wait_for()
    assert errors == [], errors
