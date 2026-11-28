"""The window never scrolls or overflows (the user's rule): at desktop, short laptop and phone sizes the sign-in page
and the app fit the screen exactly, and only inner areas scroll. Screenshots go to E2E_SHOTS. Skipped without the web
build or Chromium."""
import os
from pathlib import Path

import pytest

from tests.e2e.test_esign_browser import _sign_in, browser, new_page  # noqa: F401 (fixtures)
from tests.phase6.test_preferences_workweek import pw  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db(transaction=True)
os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')

SIZES = [(1600, 960), (1366, 768), (1280, 640), (1024, 560), (390, 700)]
FITS = """() => {
  const d = document.documentElement, b = document.body;
  return Math.max(d.scrollHeight, b.scrollHeight) <= window.innerHeight + 1 &&
         Math.max(d.scrollWidth, b.scrollWidth) <= window.innerWidth + 1 && window.scrollY === 0;
}"""


def test_sign_in_and_app_fit_the_screen(live_server, new_page, pw):  # noqa: F811
    base = live_server.url
    shots = Path(os.environ.get('E2E_SHOTS', '/tmp'))
    errors = []
    page = new_page()
    page.on('pageerror', lambda e: errors.append(str(e)))
    for w, h in SIZES:
        page.set_viewport_size({'width': w, 'height': h})
        page.goto(f'{base}/login')
        page.get_by_role('button', name='Sign in').wait_for()
        page.wait_for_timeout(1300)
        assert page.evaluate(FITS), f'sign-in page overflows at {w}x{h}'
        page.screenshot(path=str(shots / f'fit-login-{w}x{h}.png'))
    page.set_viewport_size({'width': 1600, 'height': 960})
    page.goto(f'{base}/login')
    page.get_by_role('button', name='Sign in').wait_for()
    page.wait_for_timeout(2900)                       # the request card has turned "approved"
    page.screenshot(path=str(shots / 'fit-login-approved.png'))

    _sign_in(page, base, pw['hr'].email)
    for w, h in ((1366, 768), (390, 700)):
        page.set_viewport_size({'width': w, 'height': h})
        for path in ('/dashboard', '/settings/work-week', '/employees'):
            page.goto(base + path)
            page.wait_for_timeout(900)
            assert page.evaluate(FITS), f'{path} overflows the window at {w}x{h}'
        page.screenshot(path=str(shots / f'fit-app-{w}x{h}.png'))
    assert errors == [], errors
