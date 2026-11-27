"""Appearance and menu in a real browser: a person picks a theme and dark mode (saved on their account), hides and pins
menu entries, and HR opens the work week page. Screenshots of each theme go to E2E_SHOTS. Skipped without the web
build or Chromium."""
import os
from pathlib import Path

import pytest

from hajiri.db.models import UserPreference
from tests.e2e.test_esign_browser import _sign_in, browser, new_page  # noqa: F401 (fixtures)
from tests.phase6.test_preferences_workweek import pw  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db(transaction=True)
os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')


def test_themes_menu_and_work_week(live_server, new_page, pw):  # noqa: F811
    base = live_server.url
    shots = Path(os.environ.get('E2E_SHOTS', '/tmp'))
    errors = []
    page = new_page()
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, pw['hr'].email)

    page.goto(f'{base}/me/preferences')
    page.get_by_role('button', name='Calm Ocean theme').click()
    assert page.evaluate('document.documentElement.dataset.hjTheme') == 'ocean'
    page.get_by_text('Dark', exact=True).click()
    page.wait_for_function("document.documentElement.dataset.mantineColorScheme === 'dark'")
    page.wait_for_timeout(900)                       # the save waits half a second for more changes
    value = UserPreference.objects.get(user_id=pw['hr'].user_id, key='appearance').value
    assert value['theme'] == 'ocean' and value['scheme'] == 'dark'

    page.get_by_text('Light', exact=True).click()
    page.goto(f'{base}/dashboard')
    themes = ('sage', 'indigo', 'graphite', 'ocean', 'coral', 'rhododendron', 'classic', 'carbon', 'contrast')
    for scheme in ('light', 'dark'):
        for key in themes:
            UserPreference.objects.update_or_create(user_id=pw['hr'].user_id, key='appearance',
                                                    defaults={'value': {'theme': key, 'scheme': scheme}})
            page.reload()
            page.get_by_text('Waiting for you', exact=False).first.wait_for()
            page.wait_for_timeout(400)
            page.screenshot(path=str(shots / f"theme-{key}-{scheme}.png"))
    page.goto(f'{base}/me/preferences')
    page.get_by_role('button', name='Sage & Sand theme').click()
    page.get_by_text('Light', exact=True).click()

    page.get_by_role('button', name='Arrange my menu').click()
    page.get_by_role('button', name='Hide Engage', exact=True).click()
    page.get_by_role('button', name='Pin My dashboard', exact=True).click()
    page.keyboard.press('Escape')
    nav = page.locator('nav')
    nav.get_by_text('My shortcuts', exact=True).wait_for()
    assert nav.get_by_text('Engage', exact=True).count() == 0
    page.wait_for_timeout(900)
    saved = UserPreference.objects.get(user_id=pw['hr'].user_id, key='nav').value
    assert saved['hidden'] == ['/engage'] and saved['pinned'] == ['/dashboard']

    page.goto(f'{base}/settings/work-week')
    page.get_by_text('What new employees start with', exact=True).wait_for()
    page.get_by_role('button', name='Check who changes').click()
    page.get_by_role('alert').filter(has_text='people').first.wait_for()
    page.screenshot(path=str(shots / 'work-week.png'), full_page=True)
    page.goto(f'{base}/dashboard')
    page.wait_for_timeout(800)
    page.screenshot(path=str(shots / 'dashboard-sage.png'))
    UserPreference.objects.update_or_create(user_id=pw['hr'].user_id, key='appearance', defaults={'value': {'theme': 'indigo'}})
    for path, name in (('/me/preferences', 'preferences'), ('/settings/work-week', 'hub-tabs'), ('/employees', 'employees')):
        page.goto(base + path)
        page.wait_for_timeout(1200)
        page.screenshot(path=str(shots / f'page-{name}.png'))
    assert errors == [], errors
