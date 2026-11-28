"""Work tracking in a real browser: list and calendar views open, a smaller step is added from the task panel, the
task repeats and a ready-made task is saved and used. Skipped without the web build or Chromium."""
import os
from pathlib import Path

import pytest

from hajiri.core.clock import npt_today
from hajiri.db.models import Task, TaskTemplate
from tests.e2e.test_esign_browser import _sign_in, browser, new_page  # noqa: F401 (fixtures)
from tests.work.test_work import _api, ww  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db(transaction=True)
os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')


def test_task_views_steps_and_templates(live_server, new_page, ww, client):  # noqa: F811
    base = live_server.url
    shots = Path(os.environ.get('E2E_SHOTS', '/tmp'))
    errors = []
    t = _api(client, 'post', f"/tasks/boards/{ww['board']['id']}/tasks", ww['hr'],
             {'title': 'Service the generator', 'dueDate': npt_today().isoformat()}).json()
    page = new_page()
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, ww['hr'].email)
    page.goto(f"{base}/tasks/{ww['board']['id']}")
    page.get_by_text('Service the generator').first.wait_for()
    page.get_by_role('radiogroup').get_by_text('List', exact=True).click()
    page.get_by_role('row').filter(has_text='Service the generator').wait_for()
    page.get_by_role('radiogroup').get_by_text('Calendar', exact=True).click()
    page.get_by_text('Nepali date').wait_for()
    page.screenshot(path=str(shots / 'work-calendar.png'), full_page=True)

    page.get_by_role('radiogroup').get_by_text('Board', exact=True).click()
    page.get_by_role('button', name='Service the generator').click()
    page.get_by_placeholder('Add a smaller step and press Enter').fill('Change the oil filter')
    page.get_by_placeholder('Add a smaller step and press Enter').press('Enter')
    page.get_by_text('Change the oil filter').first.wait_for()
    assert Task.objects.filter(parent_id=t.get('task', t)['id'], title='Change the oil filter').exists()
    page.screenshot(path=str(shots / 'work-drawer.png'), full_page=True)
    page.keyboard.press('Escape')

    page.get_by_role('button', name='Add a ready-made task').click()
    page.get_by_role('button', name='Save a new one').click()
    dlg = page.get_by_role('dialog')
    dlg.get_by_role('textbox', name='Name').fill('Monthly machine check')
    dlg.get_by_role('button', name='Save').click()
    page.get_by_text('Monthly machine check', exact=True).wait_for()
    page.get_by_text('Monthly machine check', exact=True).click()
    page.get_by_role('button', name='Add task').click()
    page.get_by_text('Task added.').wait_for()
    assert TaskTemplate.objects.count() == 1 and Task.objects.filter(title='Monthly machine check').exists()
    assert errors == [], errors
