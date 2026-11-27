"""Talent screens in a real browser against the built web app: the candidate opens their pre-boarding link (not signed
in), signs the offer and sends their details; HR's 9-box, hiring analytics and onboarding pages open without a script
error. Skipped without the web build or Chromium (as test_esign_browser)."""
import os
from pathlib import Path

import pytest

from hajiri.db.models import HiringOffer, PreboardingInvite
from tests.e2e.test_esign_browser import _sign_in, browser, new_page  # noqa: F401 (fixtures)
from tests.talent.test_talent import tw  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db(transaction=True)
os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')

PAGES = ['/hiring', '/hiring/analytics', '/performance/nine-box', '/performance', '/employees/onboarding']


def test_preboarding_portal_and_talent_pages(live_server, new_page, tw, client):  # noqa: F811
    from tests.talent.test_talent import _api
    base = live_server.url
    shots = Path(os.environ.get('E2E_SHOTS', '/tmp'))
    errors = []

    token = _api(client, 'post', f"/hiring/offers/{tw['offer'].pk}/preboarding", tw['hr']).json()['path'].rsplit('/', 1)[1]
    cand = new_page()
    cand.on('pageerror', lambda e: errors.append(str(e)))
    cand.goto(f'{base}/welcome/{token}')
    cand.get_by_text('Welcome, Gita').wait_for()
    cand.get_by_role('textbox', name='Your full name').fill('Gita Rai')
    cand.screenshot(path=str(shots / 'talent-offer.png'), full_page=True)
    cand.get_by_role('button', name='Accept and sign').click()
    cand.get_by_text('Your details', exact=True).wait_for()
    cand.get_by_role('textbox', name='PAN').fill('123456780')
    cand.get_by_role('textbox', name='Personal phone').fill('9812345678')
    cand.get_by_role('textbox', name='Account number').fill('00112233445566')
    cand.get_by_role('button', name='Send my details').click()
    cand.get_by_text('Thank you, we have your details').wait_for()
    cand.screenshot(path=str(shots / 'talent-preboarding.png'), full_page=True)
    inv = PreboardingInvite.objects.get()
    assert inv.status == 'submitted' and inv.accepted_name == 'Gita Rai'
    assert HiringOffer.objects.get().status == 'accepted'

    page = new_page()
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, tw['hr'].email)
    for path in PAGES:
        page.goto(base + path)
        page.wait_for_load_state('networkidle')
        assert 'Something went wrong' not in page.inner_text('body'), path
    page.goto(f'{base}/hiring/analytics')
    page.get_by_text('Offer acceptance').wait_for()
    page.screenshot(path=str(shots / 'talent-analytics.png'), full_page=True)
    assert errors == [], errors
