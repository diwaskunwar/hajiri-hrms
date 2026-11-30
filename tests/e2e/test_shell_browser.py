"""The app shell: the bell opens a notifications panel on the same page (it used to jump to another page), and a
collapsible section opens and closes (and starts open on every visit). Skipped without the web build or Chromium."""
import os
from datetime import datetime, timedelta

import pytest

from hajiri.core.clock import NPT, npt_today
from hajiri.db.models import Employee, WorkflowInstance
from tests.core.fixtures import bearer
from tests.e2e.test_esign_browser import _sign_in, browser, new_page  # noqa: F401 (fixtures)
from tests.phase6.test_preferences_workweek import pw  # noqa: F401 (fixture)

pytestmark = pytest.mark.django_db(transaction=True)
os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')


def test_bell_opens_a_panel_without_leaving_the_page(live_server, new_page, pw):  # noqa: F811
    base = live_server.url
    errors = []
    page = new_page()
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, pw['hr'].email)
    page.goto(base + '/dashboard')
    page.get_by_role('button', name='Notifications').first.click()
    panel = page.get_by_role('dialog', name='Notifications')
    panel.wait_for()
    assert page.url.endswith('/dashboard')                      # still on the same page
    panel.get_by_text('See all and phone notifications').click()
    page.wait_for_url('**/me/notifications')
    assert errors == [], errors


def test_stuck_requests_fold_open_and_can_be_approved(client, live_server, new_page, pw):  # noqa: F811
    yesterday = (npt_today() - timedelta(days=1)).isoformat()
    r = client.post('/api/v1/regularisation', {'localDate': yesterday, 'kind': 'missed_punch', 'reason': 'Forgot to clock out',
                                               'punchTime': f'{yesterday}T18:00:00+05:45', 'punchDirection': 'out'},
                    content_type='application/json', **bearer(pw['emp'].token))
    assert r.status_code == 201, r.content
    inst = WorkflowInstance.objects.get(object_id=r.json()['id'])
    WorkflowInstance.objects.filter(pk=inst.id).update(created_at=datetime.now(NPT) - timedelta(days=3))

    base = live_server.url
    page = new_page()
    _sign_in(page, base, pw['hr'].email)
    page.goto(base + '/approvals')
    sita = Employee.objects.get(pk=pw['d']['sita']).name_en
    page.get_by_text('Missed punch', exact=False).first.wait_for()
    # Shown once: either in my own list (tagged as waiting long) or under "Stuck with others", never both.
    assert page.get_by_text(sita, exact=False).count() == 1
    toggle = page.get_by_role('button', name='Stuck with others')
    if toggle.count():
        card = page.locator('.mantine-Paper-root', has=toggle)
    else:
        toggle = page.get_by_role('button', name='Waiting for your decision')
        card = page.locator('.mantine-Paper-root', has=toggle)
        assert card.get_by_text('Waiting', exact=False).count() >= 1      # the orange "waiting 3 d" tag
    assert toggle.get_attribute('aria-expanded') == 'true'                # open the first time
    approve = card.get_by_role('button', name='Approve', exact=True).first
    approve.wait_for()
    toggle.click()                                                        # fold it away
    assert toggle.get_attribute('aria-expanded') == 'false'
    approve.wait_for(state='hidden')
    toggle.click()                                                        # and open again
    approve.wait_for()
    approve.click()                                                       # decide it right here
    approve.wait_for(state='detached')
    inst.refresh_from_db()
    assert inst.state == 'approved'


def test_filters_sit_in_the_top_board_and_stay_in_view(live_server, new_page, pw):  # noqa: F811
    base = live_server.url
    shots = os.environ.get('E2E_SHOTS', '/tmp')
    page = new_page()
    page.set_viewport_size({'width': 1366, 'height': 768})
    _sign_in(page, base, pw['hr'].email)
    for path, control in (('/employees', 'Search employees'), ('/employees/onboarding', None)):
        page.goto(base + path)
        page.locator('.hj-hero .hj-toolbar').first.wait_for()          # drawn inside the header board
        if control:
            assert page.locator('.hj-hero').get_by_label(control).count() == 1
        page.locator('.mantine-AppShell-main').evaluate('el => el.scrollTo(0, 5000)')
        page.evaluate('() => { const m = document.querySelector("main"); if (m) m.scrollTop = 5000; }')
        page.wait_for_timeout(300)
        box = page.locator('.hj-hero .hj-toolbar').first.bounding_box()
        assert box and 0 <= box['y'] < 768, f'{path}: filters scrolled away'
        page.screenshot(path=f'{shots}/toolbar{path.replace("/", "-")}.png')


def test_board_shrinks_on_scroll_and_org_chart_draws_a_tree(live_server, new_page, pw):  # noqa: F811
    from hajiri.db.models import EmployeeAssignment
    from hajiri.core.clock import npt_today as _today
    d = pw['d']
    # Sita reports to Ram, so the chart has a line to draw.
    EmployeeAssignment.objects.filter(employee_id=d['sita'], valid__contains=_today()).update(manager_id=d['ram'])
    base = live_server.url
    shots = os.environ.get('E2E_SHOTS', '/tmp')
    errors = []
    page = new_page()
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.set_viewport_size({'width': 1366, 'height': 640})
    _sign_in(page, base, pw['hr'].email)
    page.goto(base + '/people/org-chart')
    page.locator('.hj-org-card').first.wait_for()
    assert page.locator('.hj-org li').count() >= 2                      # a manager and their report, joined
    assert page.locator('.hj-hero').get_by_label('Find someone').count() == 1
    page.screenshot(path=f'{shots}/org-chart.png')
    page.get_by_text('List', exact=True).click()
    page.get_by_label('Collapse', exact=False).first.wait_for()
    page.goto(base + '/employees')
    page.locator('.hj-hero .hj-toolbar').first.wait_for()
    # The test company has two people: add room so the page can scroll.
    page.evaluate('''() => { const m = document.querySelector(".hj-main"); const pad = document.createElement("div");
                             pad.style.height = "2000px"; document.querySelector(".hj-page").appendChild(pad); m.scrollTop = 600; }''')
    page.wait_for_function('() => document.documentElement.hasAttribute("data-scrolled")')
    box = page.locator('.hj-hero .hj-toolbar').first.bounding_box()
    assert box and 0 <= box['y'] < 640                                  # the filters are still on screen
    page.screenshot(path=f'{shots}/employees-scrolled.png')
    assert errors == [], errors
