"""E-signing in a real browser (Playwright, Chromium) against the live test server and the built web app
(frontend/dist): the employee signs in, opens the document, adopts a signature (typed, drawn or uploaded), fills the
name, date and text fields on the page, confirms with their password and signs.

Needs `npm run build` in frontend/ and `playwright install chromium`; skipped otherwise.
"""
import base64
import io
import os
import re
from pathlib import Path

import pytest
from django.conf import settings
from playwright.sync_api import expect

from hajiri.db.models import SignatureRequest
from tests.core.fixtures import PW, bearer
from tests.esign.test_esign import BOX, _sample_pdf

pytestmark = pytest.mark.django_db(transaction=True)
# Playwright's sync API keeps an event loop in this thread; the test's own database calls are still synchronous.
os.environ.setdefault('DJANGO_ALLOW_ASYNC_UNSAFE', 'true')

if not (Path(settings.FRONTEND_BUILD_DIR) / 'index.html').exists():
    pytest.skip('the web app is not built (npm run build in frontend/)', allow_module_level=True)
sync_api = pytest.importorskip('playwright.sync_api')


@pytest.fixture(scope='module')
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # noqa: BLE001
            pytest.skip(f'Chromium is not installed for Playwright ({e.__class__.__name__})')
        yield b
        b.close()


def _send(client, hr, employee_id, placements):
    data = _sample_pdf()
    up = client.post('/api/v1/files', {'purpose': 'signature_document', 'filename': 'a.pdf',
                                       'dataUrl': 'data:application/pdf;base64,' + base64.b64encode(data).decode()},
                     content_type='application/json', **bearer(hr.token))
    r = client.post('/api/v1/esign/requests', {'fileId': up.json()['file']['id'], 'title': 'Browser agreement',
                                               'send': True, 'signers': [{'employeeId': employee_id,
                                                                          'placements': placements}]},
                    content_type='application/json', **bearer(hr.token))
    assert r.status_code == 201, r.content
    return r.json()['request']['id']


SHOTS = Path(os.environ.get('E2E_SHOTS', '/tmp'))


@pytest.fixture
def new_page(browser, request):
    pages = []

    def make():
        p = browser.new_page(viewport={'width': 1400, 'height': 900})
        p.set_default_timeout(15000)
        pages.append(p)
        return p
    yield make
    failed = getattr(request.node, 'rep_call', None) and request.node.rep_call.failed
    for i, p in enumerate(pages):
        if failed:
            p.screenshot(path=str(SHOTS / f'{request.node.name}-{i}.png'), full_page=False)
        p.close()


def _sign_in(page, base, email):
    page.goto(f'{base}/login')
    page.get_by_role('textbox', name='Email').fill(email)
    page.get_by_role('textbox', name='Password').fill(PW)
    page.get_by_role('button', name='Sign in').click()
    page.wait_for_url(lambda u: '/login' not in u, timeout=15000)


def _open_document(page, base):
    page.goto(f'{base}/me/profile/sign')
    page.get_by_role('button', name='Review and sign').click()
    page.wait_for_selector('canvas', timeout=15000)


def _finish(page):
    page.get_by_role('button', name='Finish and sign').click()
    page.get_by_role('dialog', name='Confirm and sign').get_by_role('checkbox').check()
    page.get_by_role('textbox', name='Your Hajiri password').fill(PW)
    page.get_by_role('button', name='Sign document').click()
    # Done when the confirm dialog has gone (the server builds the signed PDF before answering).
    page.get_by_role('dialog', name='Confirm and sign').wait_for(state='detached', timeout=60000)


# The full-screen dialog fits the window: its content does not scroll and the page does not either.
FITS = '''() => {
  const c = document.querySelector('.hj-sw-content');
  const d = document.scrollingElement;
  return c && c.scrollHeight <= c.clientHeight + 1 && d.scrollHeight <= d.clientHeight + 1;
}'''


@pytest.fixture
def setup(live_server, client, demo, login_as):
    hr = login_as(['hr'])
    sita = login_as(['employee'], employee_id=demo['sita'])
    return live_server.url, client, hr, sita, demo


FIELDS = [BOX, {'page': 1, 'kind': 'name', 'x': 0.1, 'y': 0.82, 'w': 0.3, 'h': 0.03},
          {'page': 1, 'kind': 'date', 'x': 0.1, 'y': 0.86, 'w': 0.2, 'h': 0.03},
          {'page': 0, 'kind': 'text', 'label': 'Employee ID', 'x': 0.1, 'y': 0.3, 'w': 0.3, 'h': 0.03}]


def test_typed_signature_with_fields(new_page, setup):
    base, client, hr, sita, demo = setup
    rid = _send(client, hr, demo['sita'], FIELDS)
    page = new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, sita.email)
    _open_document(page, base)

    page.get_by_role('button', name='Adopt your signature').click()
    page.locator('.mantine-SegmentedControl-label', has_text='Type').click()
    page.get_by_label('Your full name').fill('Sita Sharma')
    page.get_by_role('button', name='Adopt signature').click()

    # Name and date are pre-filled; the name is edited, the text field typed.
    page.get_by_role('textbox', name='Full name', exact=True).fill('Sita K. Sharma')
    page.get_by_role('textbox', name='Employee ID', exact=True).fill('NS-0042')
    _finish(page)

    r = SignatureRequest.objects.get(pk=rid)
    assert r.status == 'completed'
    values = r.signers.get().field_values
    assert values[0] is None and values[1] == 'Sita K. Sharma' and values[3] == 'NS-0042' and values[2]
    # Closing and reopening the page must not crash (pdf.js document clean-up).
    page.goto(f'{base}/me/profile/sign')
    page.get_by_text('Signed copy').first.wait_for(timeout=30000)   # the list has loaded with the finished copy
    page.get_by_role('button', name='Open', exact=True).click()
    page.wait_for_selector('canvas', timeout=15000)
    page.keyboard.press('Escape')
    assert errors == []


def test_drawn_signature(new_page, setup):
    base, client, hr, sita, demo = setup
    rid = _send(client, hr, demo['sita'], [BOX])
    page = new_page()
    _sign_in(page, base, sita.email)
    _open_document(page, base)
    page.get_by_role('button', name='Adopt your signature').click()
    pad = page.get_by_role('dialog', name='Adopt your signature').locator('canvas').first
    box = pad.bounding_box()
    page.mouse.move(box['x'] + 40, box['y'] + box['height'] * 0.6)
    page.mouse.down()
    for i in range(1, 12):
        page.mouse.move(box['x'] + 40 + i * 30, box['y'] + box['height'] * (0.4 + 0.3 * (i % 2)), steps=3)
    page.mouse.up()
    page.get_by_role('button', name='Adopt signature').click()
    _finish(page)
    assert SignatureRequest.objects.get(pk=rid).status == 'completed'


def test_uploaded_signature_image(new_page, setup, tmp_path):
    from PIL import Image, ImageDraw
    base, client, hr, sita, demo = setup
    rid = _send(client, hr, demo['sita'], [BOX])
    photo = Image.new('RGB', (800, 300), (245, 243, 238))            # off-white paper
    ImageDraw.Draw(photo).line([(60, 220), (250, 70), (420, 230), (720, 90)], fill=(25, 35, 90), width=9)
    path = tmp_path / 'my-signature.jpg'
    photo.save(path, 'JPEG')

    page = new_page()
    _sign_in(page, base, sita.email)
    _open_document(page, base)
    page.get_by_role('button', name='Adopt your signature').click()
    page.locator('.mantine-SegmentedControl-label', has_text='Upload').click()
    with page.expect_file_chooser() as fc:
        page.get_by_role('button', name='Choose an image of your signature').click()
    fc.value.set_files(str(path))
    page.get_by_text('Background removal').wait_for()
    page.get_by_role('button', name='Adopt signature').click()
    _finish(page)
    r = SignatureRequest.objects.get(pk=rid)
    assert r.status == 'completed'
    # The stored signature is a transparent PNG (the paper was removed).
    from hajiri.files.store import read_file
    from PIL import Image as PILImage
    png = PILImage.open(io.BytesIO(read_file(str(r.company_id), str(r.signers.get().signature_file_id))['data']))
    assert png.mode == 'RGBA' and png.getpixel((0, 0))[3] == 0


def test_hr_places_drags_and_sends(new_page, setup, tmp_path):
    base, client, hr, sita, demo = setup
    pdf_path = tmp_path / 'contract.pdf'
    pdf_path.write_bytes(_sample_pdf())
    page = new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, hr.email)
    page.goto(f'{base}/employees/signatures')
    page.get_by_role('button', name='Send a document').click()
    with page.expect_file_chooser() as fc:
        page.get_by_role('button', name='Upload PDF (max 4 MB)').click()
    fc.value.set_files(str(pdf_path))
    page.get_by_text('agreement.pdf').or_(page.get_by_text('contract.pdf')).first.wait_for(timeout=15000)
    page.get_by_role('textbox', name='Title').fill('Contract from the browser')
    page.get_by_role('button', name='Next').click()                                 # 2. signers
    _add_people(page, 'Sita Sharma (E001)')
    page.get_by_role('button', name='Next').click()                                 # 3. place fields
    page.wait_for_selector('canvas', timeout=15000)

    sheet = page.locator('[data-page="1"]')
    box = sheet.bounding_box()
    sheet.click(position={'x': box['width'] * 0.3, 'y': box['height'] * 0.7})       # a signature (the default type)
    field = page.locator('[data-box]').first
    fb = field.bounding_box()
    page.mouse.move(fb['x'] + 20, fb['y'] + 10)                                     # drag it 60px right
    page.mouse.down()
    page.mouse.move(fb['x'] + 80, fb['y'] + 10, steps=5)
    page.mouse.up()

    page.get_by_role('button', name='Text', exact=True).click()                     # a labelled text field
    sheet.click(position={'x': box['width'] * 0.3, 'y': box['height'] * 0.85})
    page.get_by_role('textbox', name='Field label').fill('Employee ID')

    page.get_by_role('button', name='Initials', exact=True).click()                 # initials, then on every page
    sheet.click(position={'x': box['width'] * 0.85, 'y': box['height'] * 0.93})
    page.get_by_role('button', name='Copy to every page').click()
    page.get_by_role('button', name='Me (fill now)').first.click()                      # HR's own text, printed in at send
    sheet.click(position={'x': box['width'] * 0.6, 'y': box['height'] * 0.1})
    page.get_by_role('textbox', name='Your text').fill('Hetauda site')
    page.screenshot(path=str(Path(os.environ.get('E2E_SHOTS', '/tmp')) / 'esign-editor.png'))
    assert page.evaluate(FITS), 'the dialog must fit the window; only its panels scroll'

    page.get_by_role('button', name='Next').click()                                 # 4. review and send
    page.get_by_role('button', name='Send', exact=True).click()
    page.get_by_role('dialog', name='Send a document for signing').wait_for(state='detached', timeout=30000)

    r = SignatureRequest.objects.get(title='Contract from the browser')
    assert r.status == 'sent'
    placements = r.signers.get().placements
    assert [p['kind'] for p in placements] == ['signature', 'text', 'initials', 'initials']
    assert [(f['kind'], f['value']) for f in r.prefilled] == [('text', 'Hetauda site')]
    assert placements[1]['label'] == 'Employee ID' and {p['page'] for p in placements[2:]} == {0, 1}
    # The drag moved the box right of where it was dropped (centred on 30% of the width).
    assert placements[0]['x'] > 0.3 - 0.15 + 0.03
    assert errors == []


def test_sidebar_shows_documents_for_hr_and_employees(new_page, setup):
    base, client, hr, sita, demo = setup
    _send(client, hr, demo['sita'], [BOX])          # one document waiting for Sita
    shots = Path(os.environ.get('E2E_SHOTS', '/tmp'))

    page = new_page()
    _sign_in(page, base, hr.email)
    page.goto(f'{base}/employees/signatures')
    nav = page.locator('.hj-nav')
    nav.get_by_text('People & HR').wait_for()
    assert nav.get_by_role('link', name='E-signatures').is_visible()           # opened: it is the current page
    nav.get_by_text('Payroll', exact=True).click()                                # expand another entry
    nav.get_by_role('link', name='Loans & advances').wait_for()
    page.screenshot(path=str(shots / 'nav-hr.png'))

    page = new_page()
    _sign_in(page, base, sita.email)
    nav = page.locator('.hj-nav')
    nav.get_by_text('My documents').click()
    nav.get_by_role('link', name='Sign documents').wait_for()
    expect(nav.get_by_role('link', name='Sign documents')).to_have_text(re.compile(r'1\s*$'))   # the waiting count, loads a moment later
    nav.get_by_role('link', name='Sign documents').click()
    page.wait_for_url('**/me/profile/sign')
    page.get_by_role('heading', name='Sign documents').or_(page.get_by_text('Sign documents').nth(1)).first.wait_for()
    page.wait_for_timeout(500)
    print('URL after click:', page.url)
    page.screenshot(path=str(shots / 'nav-employee.png'))


def test_saved_signature_is_used_without_asking(new_page, setup):
    base, client, hr, sita, demo = setup
    rid = _send(client, hr, demo['sita'], [BOX])
    page = new_page()
    _sign_in(page, base, sita.email)

    # Set it up once under Profile → My signature.
    page.goto(f'{base}/me/profile/signature')
    page.get_by_role('button', name='Set up my signature').click()
    page.locator('.mantine-SegmentedControl-label', has_text='Type').click()
    page.get_by_role('textbox', name='Your full name').fill('Sita Sharma')
    page.get_by_role('button', name='Save signature').click()
    page.get_by_role('img', name='Your saved signature').wait_for()

    # The document opens with it already in place: straight to Finish.
    _open_document(page, base)
    page.get_by_text('Your saved signature').wait_for()
    _finish(page)
    r = SignatureRequest.objects.get(pk=rid)
    assert r.status == 'completed'
    from hajiri.db.models import SavedSignature
    assert r.signers.get().signature_file is not None
    assert SavedSignature.objects.filter(user_id=sita.user_id).exists()


def test_after_signing_my_boxes_show_what_i_signed(new_page, setup, login_as):
    base, client, hr, sita, demo = setup
    login_as(['employee'], employee_id=demo['ram'])
    data = _sample_pdf()
    up = client.post('/api/v1/files', {'purpose': 'signature_document', 'filename': 'a.pdf',
                                       'dataUrl': 'data:application/pdf;base64,' + base64.b64encode(data).decode()},
                     content_type='application/json', **bearer(hr.token))
    name_box = {'page': 1, 'kind': 'name', 'x': 0.1, 'y': 0.82, 'w': 0.3, 'h': 0.03}
    r = client.post('/api/v1/esign/requests', {
        'fileId': up.json()['file']['id'], 'title': 'Two signers', 'send': True, 'sequential': True,
        'signers': [{'employeeId': demo['sita'], 'placements': [BOX, name_box]},
                    {'employeeId': demo['ram'], 'placements': [{**BOX, 'x': 0.55}]}]},
        content_type='application/json', **bearer(hr.token))
    assert r.status_code == 201
    page = new_page()
    _sign_in(page, base, sita.email)
    _open_document(page, base)
    page.get_by_role('button', name='Adopt your signature').click()
    page.locator('.mantine-SegmentedControl-label', has_text='Type').click()
    page.get_by_role('textbox', name='Your full name').fill('Sita Sharma')
    page.get_by_role('button', name='Adopt signature').click()
    page.get_by_role('textbox', name='Full name', exact=True).fill('Sita K. Sharma')
    _finish(page)
    # Reopen while Ram has not signed: my boxes show my typed name and the signature I signed with.
    page.get_by_role('button', name='Open', exact=True).click()
    page.wait_for_selector('canvas')
    page.get_by_text('Sita K. Sharma').wait_for()
    assert page.get_by_role('img', name='Your signature').first.is_visible()
    assert page.get_by_text('Ram Thapa signs here').first.is_visible()


def test_signer_fills_initials_checkbox_and_dropdown(new_page, setup):
    """Initials are made from the name, a checkbox is ticked on the page, a dropdown is chosen; the walk-through
    button leads from one to the next and the signed copy records all of it."""
    base, client, hr, sita, demo = setup
    rid = _send(client, hr, demo['sita'], [
        BOX,
        {'page': 0, 'kind': 'initials', 'x': 0.85, 'y': 0.92, 'w': 0.08, 'h': 0.04},
        {'page': 1, 'kind': 'initials', 'x': 0.85, 'y': 0.92, 'w': 0.08, 'h': 0.04},
        {'page': 0, 'kind': 'checkbox', 'label': 'I have read the policy', 'x': 0.1, 'y': 0.3, 'w': 0.03, 'h': 0.02},
        {'page': 0, 'kind': 'select', 'label': 'Shirt size', 'options': ['S', 'M', 'L'], 'x': 0.1, 'y': 0.4, 'w': 0.2, 'h': 0.03},
    ])
    page = new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, sita.email)
    _open_document(page, base)
    page.get_by_role('button', name='Adopt your signature').click()
    page.locator('.mantine-SegmentedControl-label', has_text='Type').click()
    page.get_by_label('Your full name').fill('Sita Sharma')
    page.get_by_role('button', name='Adopt signature').click()
    page.get_by_role('img', name='Your initials').first.wait_for()               # typed for her from her name
    page.get_by_role('checkbox', name='I have read the policy').click()
    page.get_by_role('combobox', name='Shirt size').select_option('M')
    page.screenshot(path=str(Path(os.environ.get('E2E_SHOTS', '/tmp')) / 'esign-signing.png'))
    assert page.evaluate(FITS), 'the dialog must fit the window; only its panels scroll'
    _finish(page)
    s = SignatureRequest.objects.get(pk=rid).signers.get()
    assert s.status == 'signed' and s.initials_file_id is not None
    assert s.field_values == [None, None, None, 'true', 'M']
    assert errors == []


def test_hr_sends_a_voided_document_again(new_page, setup):
    base, client, hr, sita, demo = setup
    rid = _send(client, hr, demo['sita'], [BOX])
    r = client.post(f'/api/v1/esign/requests/{rid}/void', {'reason': 'Wrong date'}, content_type='application/json',
                    **bearer(hr.token))
    assert r.status_code == 200
    page = new_page()
    _sign_in(page, base, hr.email)
    page.goto(f'{base}/employees/signatures')
    page.get_by_role('cell', name='Browser agreement').first.click()
    page.get_by_role('button', name='Send again').click()
    page.get_by_role('dialog', name='Edit draft').wait_for()
    page.get_by_text('New fields go to').wait_for()                   # opened at "Place fields", fields kept
    page.wait_for_selector('[data-box]', timeout=15000)
    page.get_by_role('button', name='Next').click()
    page.get_by_role('button', name='Send', exact=True).click()
    page.get_by_role('dialog', name='Edit draft').wait_for(state='detached', timeout=30000)
    assert SignatureRequest.objects.filter(title='Browser agreement', status='sent').count() == 1
    assert SignatureRequest.objects.get(pk=rid).status == 'voided'


def _add_people(page, *names):
    """Step 2: click each name in "Add people" (each click adds that person)."""
    box = page.get_by_role('textbox', name='Add people').or_(page.get_by_role('combobox', name='Add people')).first
    for n in names:
        box.click()
        page.get_by_role('option', name=n).click()
        page.locator('.hj-person', has_text=n.split(' (')[0]).first.wait_for()


def _editor_type(page, scope, text):
    """Type at the end of the document editor."""
    ed = scope.locator('.hj-letter-editor .ProseMirror')
    ed.click()
    page.keyboard.press('ControlOrMeta+End')
    page.keyboard.press('End')
    page.keyboard.type(text)


def test_hr_writes_a_letter_in_the_editor_and_places_fields(new_page, setup, login_as):
    """Write or use a template: the offer letter opens in the document editor with a live preview; a detail chip and
    signature lines are inserted from the toolbar; the next steps place the signing fields on the page."""
    base, client, hr, sita, demo = setup
    login_as(['employee'], employee_id=demo['ram'])                    # Ram signs for the company: needs a sign-in
    shots = Path(os.environ.get('E2E_SHOTS', '/tmp'))
    page = new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, hr.email)
    page.goto(f'{base}/employees/signatures')
    page.get_by_role('button', name='Send a document').click()
    page.locator('.mantine-SegmentedControl-label', has_text='Write or use a template').click()
    page.get_by_role('textbox', name='Start from').or_(page.get_by_role('combobox', name='Start from')).first.click()
    page.get_by_role('option', name='Offer letter').click()
    page.locator('.hj-letter-editor .ProseMirror').wait_for()
    assert page.locator('.hj-letter-editor .hj-chip', has_text='Employee full name').count() >= 1   # details are chips
    _editor_type(page, page, ' Welcome to the team. ')
    page.get_by_role('button', name='Insert detail').click()
    page.get_by_role('menuitem', name='Line manager').click()
    before = page.locator('.hj-letter-editor table[data-sign]').count()
    page.get_by_role('button', name='Insert signature lines').click()
    lines = page.get_by_role('dialog', name='Insert signature lines')
    lines.get_by_role('textbox', name='Add a line').fill('Employee ID')
    lines.get_by_role('button', name='Add', exact=True).click()
    lines.get_by_role('checkbox', name='Full name').uncheck()
    lines.get_by_role('button', name='Insert', exact=True).click()             # both sides (the default)
    assert page.locator('.hj-letter-editor table[data-sign]').count() == before + 1
    page.locator('.hj-letter-preview canvas').first.wait_for(timeout=20000)     # the live preview
    page.wait_for_timeout(1200)
    page.screenshot(path=str(shots / 'esign-letter.png'))
    page.get_by_role('button', name='Next').click()

    page.get_by_role('textbox', name='The letter is for').or_(page.get_by_role('combobox', name='The letter is for')).first.click()
    page.get_by_role('option', name='Sita Sharma (E001)').click()          # adds Sita to the people
    _add_people(page, 'Ram Thapa (E002)')
    page.get_by_role('button', name='Move Ram Thapa up').click()           # Ram first
    page.locator('.mantine-SegmentedControl-label', has_text='In order (1 → 2 → 3)').click()
    page.screenshot(path=str(shots / 'esign-people.png'))
    page.get_by_role('button', name='Next').click()

    page.get_by_text('New fields go to').wait_for(timeout=30000)
    page.wait_for_selector('canvas', timeout=15000)
    assert page.locator('[data-box]').count() == 0                     # HR places the fields
    sheet = page.locator('[data-page="0"]')
    box = sheet.bounding_box()
    sheet.click(position={'x': box['width'] * 0.3, 'y': box['height'] * 0.75})    # Ram's signature (first signer)
    page.get_by_role('button', name='Sita Sharma').first.click()                   # new fields go to Sita
    sheet.click(position={'x': box['width'] * 0.7, 'y': box['height'] * 0.75})
    page.get_by_role('button', name='Date signed', exact=True).click()
    sheet.click(position={'x': box['width'] * 0.7, 'y': box['height'] * 0.85})
    page.wait_for_timeout(300)
    page.screenshot(path=str(shots / 'esign-letter-fields.png'))
    page.get_by_role('button', name='Next').click()
    page.get_by_role('button', name='Send', exact=True).click()
    page.get_by_role('dialog', name='Send a document for signing').wait_for(state='detached', timeout=30000)

    r = SignatureRequest.objects.get(title__startswith='Offer of employment')
    assert r.status == 'sent' and r.sequential
    signers = list(r.signers.order_by('sort_order'))
    assert [str(s.employee_id) for s in signers] == [demo['ram'], demo['sita']]
    assert [p['kind'] for p in signers[0].placements] == ['signature']
    assert [p['kind'] for p in signers[1].placements] == ['signature', 'date']
    assert errors == []


def test_issue_a_letter_edit_it_and_send_it_for_signing(new_page, setup):
    """Documents → Letters → Issue a letter: edit this letter in the document editor (a detail chip from the menu),
    the preview follows; Send for signing opens the signing steps with the letter and employee already chosen."""
    base, client, hr, sita, demo = setup
    page = new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, hr.email)
    page.goto(f'{base}/employees/documents')
    page.locator('.mantine-SegmentedControl-label', has_text='Letters').first.click()
    page.get_by_role('button', name='Issue a letter').click()
    drawer = page.get_by_role('dialog', name='Issue a letter')
    drawer.get_by_role('textbox', name='Employee').or_(drawer.get_by_role('combobox', name='Employee')).first.click()
    page.get_by_role('option', name='Sita Sharma (E001)').click()
    drawer.get_by_role('textbox', name='Letter').or_(drawer.get_by_role('combobox', name='Letter')).first.click()
    page.get_by_role('option', name='Appointment letter').click()
    _editor_type(page, drawer, ' Welcome aboard, ')
    drawer.get_by_role('button', name='Insert detail').click()
    page.get_by_role('menuitem', name='Employee first name').click()
    page.frame_locator('iframe[title="Letter preview"]').get_by_text('Welcome aboard').wait_for(timeout=15000)
    page.wait_for_timeout(500)
    page.screenshot(path=str(Path(os.environ.get('E2E_SHOTS', '/tmp')) / 'issue-letter.png'))
    assert page.evaluate(FITS), 'the letter screen must fit the window; only its sides scroll'

    drawer.get_by_role('button', name='Send for signing').click()
    wizard = page.get_by_role('dialog', name='Send a document for signing')
    wizard.get_by_text('The letter is for').wait_for()
    wizard.get_by_role('button', name='Next').click()                     # makes the letter with Sita's details
    wizard.get_by_text('New fields go to').wait_for(timeout=30000)
    page.wait_for_selector('[data-page="0"]', timeout=15000)
    sheet = page.locator('[data-page="0"]')
    box = sheet.bounding_box()
    sheet.click(position={'x': box['width'] * 0.3, 'y': box['height'] * 0.8})    # her signature
    wizard.get_by_role('button', name='Date signed', exact=True).click()
    sheet.click(position={'x': box['width'] * 0.7, 'y': box['height'] * 0.8})
    wizard.get_by_role('button', name='Next').click()
    wizard.get_by_role('button', name='Send', exact=True).click()
    wizard.wait_for(state='detached', timeout=30000)

    r = SignatureRequest.objects.get(title__startswith='Letter of appointment')
    assert r.status == 'sent'
    s = r.signers.get()
    assert str(s.employee_id) == demo['sita'] and [p['kind'] for p in s.placements] == ['signature', 'date']
    assert errors == []


def test_issue_a_blank_letter_typed_by_hr(new_page, setup):
    """Issue a letter → Letter → Blank letter: HR types the subject and text, the preview follows, Issue letter saves
    it without a template. The menu also offers Upload a Word file and Upload a PDF to sign."""
    from hajiri.db.models import IssuedLetter
    base, client, hr, sita, demo = setup
    page = new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, hr.email)
    page.goto(f'{base}/employees/documents')
    page.locator('.mantine-SegmentedControl-label', has_text='Letters').first.click()
    page.get_by_role('button', name='Issue a letter').click()
    drawer = page.get_by_role('dialog', name='Issue a letter')
    drawer.get_by_role('textbox', name='Employee').or_(drawer.get_by_role('combobox', name='Employee')).first.click()
    page.get_by_role('option', name='Sita Sharma (E001)').click()
    drawer.get_by_role('textbox', name='Letter').or_(drawer.get_by_role('combobox', name='Letter')).first.click()
    expect(page.get_by_role('option', name='Upload a Word file (.docx)')).to_be_visible()
    expect(page.get_by_role('option', name='Upload a PDF to sign')).to_be_visible()
    page.get_by_role('option', name='Blank letter').click()
    drawer.get_by_role('textbox', name='Subject').fill('Thank you note')
    _editor_type(page, drawer, ' Thank you for your hard work this year.')
    page.frame_locator('iframe[title="Letter preview"]').get_by_text('hard work this year').wait_for(timeout=15000)
    assert page.evaluate(FITS)
    issue = drawer.get_by_role('button', name='Issue letter')
    with page.context.expect_page():
        if not issue.is_enabled():
            drawer.get_by_label('Issue anyway with these left blank').check()
        issue.click()
    page.get_by_text('issued.').first.wait_for(timeout=15000)
    row = IssuedLetter.objects.get(subject='Thank you note')
    assert row.template_id is None and row.template_code == 'custom' and 'hard work this year' in row.html
    assert errors == []


def test_signer_fills_choice_attachment_and_sees_note_and_company(new_page, setup):
    """Part 2 fields on the signer's screen: a note to read, company and job title filled in, a radio choice, and an
    attachment uploaded straight away; the signed record keeps the file."""
    from hajiri.db.models import Employee
    base, client, hr, sita, demo = setup
    Employee.objects.filter(pk=demo['sita']).update(designation='Site Engineer')
    f = lambda **kw: {'x': 0.1, 'y': 0.1, 'w': 0.35, 'h': 0.03, 'page': 0, **kw}  # noqa: E731
    rid = _send(client, hr, demo['sita'], [
        BOX, f(kind='company', y=0.2), f(kind='title', y=0.25),
        f(kind='radio', label='Shift', options=['Day', 'Night'], y=0.3),
        f(kind='note', note='Attach both sides of your citizenship.', y=0.35, h=0.04),
        f(kind='attachment', label='Citizenship', y=0.42)])
    page = new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, sita.email)
    _open_document(page, base)
    page.get_by_text('Attach both sides of your citizenship.').first.wait_for()
    assert page.get_by_role('textbox', name='Job title', exact=True).input_value() == 'Site Engineer'
    page.get_by_role('button', name='Adopt your signature').click()
    page.locator('.mantine-SegmentedControl-label', has_text='Type').click()
    page.get_by_label('Your full name').fill('Sita Sharma')
    page.get_by_role('button', name='Adopt signature').click()
    page.get_by_role('radio', name='Night').check()
    with page.expect_file_chooser() as fc:
        page.get_by_role('button', name='Add file: Citizenship').click()
    fc.value.set_files(files=[{'name': 'citizenship.pdf', 'mimeType': 'application/pdf', 'buffer': _sample_pdf(1)}])
    page.get_by_role('button', name='Change file for Citizenship').wait_for(timeout=15000)
    _finish(page)
    s = SignatureRequest.objects.get(pk=rid).signers.get()
    assert s.status == 'signed'
    assert s.field_values[2] == 'Site Engineer' and s.field_values[3] == 'Night' and s.field_values[4] is None
    assert s.field_values[5]['name'] == 'citizenship.pdf'
    assert errors == []


def test_editor_groups_fields_and_saves_one_to_reuse(new_page, setup):
    """Send a document → Place fields: the field list is grouped; a choice field set up once is saved and placed
    again from Saved fields."""
    base, client, hr, sita, demo = setup
    page = new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    _sign_in(page, base, hr.email)
    page.goto(f'{base}/employees/signatures')
    page.get_by_role('button', name='Send a document').click()
    wizard = page.get_by_role('dialog', name='Send a document for signing')
    wizard.locator('input[type=file]').set_input_files(
        files=[{'name': 'Form.pdf', 'mimeType': 'application/pdf', 'buffer': _sample_pdf(1)}])
    wizard.get_by_role('textbox', name='Title').fill('Joining form')
    wizard.get_by_role('button', name='Next').click()
    _add_people(page, 'Sita Sharma (E001)')
    wizard.get_by_role('button', name='Next').click()
    page.wait_for_selector('[data-page="0"]', timeout=15000)
    for heading in ('Signing', 'About them', 'They fill in'):
        expect(wizard.get_by_text(heading, exact=True)).to_be_visible()
    sheet = page.locator('[data-page="0"]')
    box = sheet.bounding_box()
    sheet.click(position={'x': box['width'] * 0.3, 'y': box['height'] * 0.8})          # her signature
    wizard.get_by_role('button', name='Choice', exact=True).click()
    sheet.click(position={'x': box['width'] * 0.3, 'y': box['height'] * 0.3})
    wizard.get_by_role('textbox', name='Field label').fill('Shift')
    wizard.get_by_role('textbox', name='Options').fill('Day\nNight')
    wizard.get_by_role('button', name='Save to my fields').click()
    wizard.get_by_role('textbox', name='Name it').fill('Shift choice')
    wizard.get_by_role('button', name='Save', exact=True).click()
    page.get_by_text('Saved as "Shift choice"').first.wait_for()
    wizard.get_by_role('button', name='Close field settings').click()
    wizard.get_by_role('button', name='Shift choice', exact=True).click()
    sheet.click(position={'x': box['width'] * 0.3, 'y': box['height'] * 0.5})
    expect(wizard.get_by_role('textbox', name='Field label')).to_have_value('Shift')
    assert errors == []
