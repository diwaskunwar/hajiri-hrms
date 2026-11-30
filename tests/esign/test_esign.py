"""E-signatures end to end over the API: HR uploads a PDF and sends it, employees sign in order with their password,
the last signature builds a PDF whose embedded signatures validate, and the guard rails hold (strangers, drafts,
turns, wrong passwords, declines, voids, the append-only trail)."""
import base64
import hashlib
import io

import pytest
from django.db import connection, transaction
from django.db.utils import DatabaseError

from hajiri.db.models import SignatureEvent, SignatureRequest
from hajiri.esign import pdf as esign_pdf
from tests.core.fixtures import PW, bearer

pytestmark = pytest.mark.django_db


def _sample_pdf(pages: int = 2) -> bytes:
    """A small valid PDF with `pages` A4 pages of text."""
    objs, kids = [], []
    font = 3 + pages * 2
    for i in range(pages):
        stream = f'BT /F1 18 Tf 72 760 Td (Agreement page {i + 1}) Tj ET'.encode()
        page_no, content_no = 3 + i * 2, 4 + i * 2
        kids.append(f'{page_no} 0 R')
        objs.append((page_no, f'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {content_no} 0 R '
                              f'/Resources << /Font << /F1 {font} 0 R >> >> >>'.encode()))
        objs.append((content_no, b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream'))
    objs = [(1, b'<< /Type /Catalog /Pages 2 0 R >>'),
            (2, f'<< /Type /Pages /Kids [{" ".join(kids)}] /Count {pages} >>'.encode())] + objs + \
           [(font, b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>')]
    out, offsets = io.BytesIO(), {}
    out.write(b'%PDF-1.7\n')
    for no, body in sorted(objs):
        offsets[no] = out.tell()
        out.write(b'%d 0 obj\n' % no + body + b'\nendobj\n')
    xref = out.tell()
    n = max(offsets) + 1
    out.write(b'xref\n0 %d\n0000000000 65535 f \n' % n)
    for no in range(1, n):
        out.write(b'%010d 00000 n \n' % offsets[no])
    out.write(b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (n, xref))
    return out.getvalue()


def _signature_png() -> str:
    from PIL import Image, ImageDraw
    im = Image.new('RGBA', (300, 100), (255, 255, 255, 0))
    ImageDraw.Draw(im).line([(10, 80), (90, 20), (170, 85), (290, 30)], fill=(20, 40, 120, 255), width=5)
    buf = io.BytesIO()
    im.save(buf, 'PNG')
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()


BOX = {'page': 1, 'x': 0.1, 'y': 0.7, 'w': 0.35, 'h': 0.1}


@pytest.fixture
def people(demo, login_as):
    return {
        'hr': login_as(['hr']),
        'sita': login_as(['employee'], employee_id=demo['sita']),
        'ram': login_as(['employee'], employee_id=demo['ram']),
        'stranger': login_as(['employee']),
    }


def _api(client, method, path, who, body=None):
    fn = getattr(client, method)
    kw = bearer(who.token)
    if body is not None:
        return fn(f'/api/v1{path}', body, content_type='application/json', **kw)
    return fn(f'/api/v1{path}', **kw)


def _upload(client, who, data: bytes) -> str:
    r = _api(client, 'post', '/files', who, {'purpose': 'signature_document', 'filename': 'agreement.pdf',
                                             'dataUrl': 'data:application/pdf;base64,' + base64.b64encode(data).decode()})
    assert r.status_code == 201, r.content
    return r.json()['file']['id']


def _create(client, people, demo, *, sequential=True, send=True, data=None):
    file_id = _upload(client, people['hr'], data or _sample_pdf())
    r = _api(client, 'post', '/esign/requests', people['hr'], {
        'fileId': file_id, 'title': 'Employment agreement', 'sequential': sequential, 'send': send,
        'signers': [{'employeeId': demo['sita'], 'placements': [BOX]},
                    {'employeeId': demo['ram'], 'placements': [{**BOX, 'x': 0.55}]}]})
    assert r.status_code == 201, r.content
    return r.json()['request']


def _sign(client, who, request_id, password=PW, values=None, initials=None):
    body = {'signature': _signature_png(), 'consent': True, 'password': password}
    if values is not None:
        body['values'] = values
    if initials is not None:
        body['initials'] = initials
    return _api(client, 'post', f'/esign/requests/{request_id}/sign', who, body)


def test_full_flow_sequential_signing_builds_a_valid_signed_pdf(client, people, demo):
    original = _sample_pdf()
    req = _create(client, people, demo, data=original)
    assert req['status'] == 'sent' and req['total'] == 2 and req['pageCount'] == 2
    assert req['originalSha256'] == hashlib.sha256(original).hexdigest()

    # Ram is second: not his turn yet.
    mine = _api(client, 'get', '/esign/mine', people['ram']).json()['requests']
    assert mine[0]['me']['myTurn'] is False
    assert _sign(client, people['ram'], req['id']).status_code == 409

    assert _api(client, 'post', f"/esign/requests/{req['id']}/viewed", people['sita']).status_code == 200
    r = _sign(client, people['sita'], req['id'])
    assert r.status_code == 200, r.content
    assert r.json()['request']['signed'] == 1 and r.json()['request']['status'] == 'sent'
    assert _api(client, 'get', f"/esign/requests/{req['id']}/signed", people['sita']).status_code == 409

    r = _sign(client, people['ram'], req['id'])
    assert r.status_code == 200, r.content
    assert r.json()['request']['status'] == 'completed'

    signed = _api(client, 'get', f"/esign/requests/{req['id']}/signed", people['ram'])
    assert signed.status_code == 200 and signed['Content-Type'] == 'application/pdf'
    data = signed.content
    assert data.startswith(original)                     # the original is untouched, everything else is appended
    report = esign_pdf.signature_report(data)
    assert [s['field'] for s in report] == ['Signature1', 'Signature2']
    assert all(s['intact'] for s in report)

    v = _api(client, 'get', f"/esign/requests/{req['id']}/verify", people['hr']).json()
    assert v['signedSha256Matches'] and v['originalPreserved']
    assert [s['approval'] for s in v['signers']] == ['valid', 'valid']

    kinds = list(SignatureEvent.objects.filter(request_id=req['id']).order_by('at').values_list('kind', flat=True))
    assert kinds[:2] == ['created', 'sent'] and kinds[-1] == 'completed' and kinds.count('signed') == 2


def test_parallel_signing_lets_anyone_sign_first(client, people, demo):
    req = _create(client, people, demo, sequential=False)
    assert _sign(client, people['ram'], req['id']).status_code == 200
    assert _sign(client, people['sita'], req['id']).json()['request']['status'] == 'completed'


def test_wrong_password_is_refused_and_nothing_is_recorded(client, people, demo):
    req = _create(client, people, demo)
    r = _sign(client, people['sita'], req['id'], password='not-my-password')
    assert r.status_code == 401
    assert _api(client, 'get', f"/esign/requests/{req['id']}", people['hr']).json()['request']['signed'] == 0


def test_strangers_and_drafts_are_not_found(client, people, demo):
    draft = _create(client, people, demo, send=False)
    assert draft['status'] == 'draft'
    # A signer cannot see a draft; someone who is not a signer cannot see anything.
    assert _api(client, 'get', f"/esign/requests/{draft['id']}", people['sita']).status_code == 404
    assert _api(client, 'get', '/esign/mine', people['sita']).json()['requests'] == []
    sent = _create(client, people, demo)
    for path in ('', '/original', '/verify'):
        assert _api(client, 'get', f"/esign/requests/{sent['id']}{path}", people['stranger']).status_code == 404
    assert _sign(client, people['stranger'], sent['id']).status_code == 404
    # Employees cannot list or create.
    assert _api(client, 'get', '/esign/requests', people['sita']).status_code == 403


def test_hr_cannot_reuse_someone_elses_file(client, people, demo, login_as):
    other_hr = login_as(['hr'])
    file_id = _upload(client, other_hr, _sample_pdf())
    r = _api(client, 'post', '/esign/requests', people['hr'], {
        'fileId': file_id, 'title': 'x', 'signers': [{'employeeId': demo['sita'], 'placements': [BOX]}]})
    assert r.status_code == 400


def test_send_needs_a_box_for_every_signer(client, people, demo):
    file_id = _upload(client, people['hr'], _sample_pdf())
    r = _api(client, 'post', '/esign/requests', people['hr'], {
        'fileId': file_id, 'title': 'No boxes', 'send': True, 'signers': [{'employeeId': demo['sita']}]})
    assert r.status_code == 400 and 'signature box' in r.json()['error']


def test_box_on_a_missing_page_is_refused(client, people, demo):
    file_id = _upload(client, people['hr'], _sample_pdf(1))
    r = _api(client, 'post', '/esign/requests', people['hr'], {
        'fileId': file_id, 'title': 'x', 'signers': [{'employeeId': demo['sita'], 'placements': [{**BOX, 'page': 3}]}]})
    assert r.status_code == 400


def test_decline_ends_the_request(client, people, demo):
    req = _create(client, people, demo)
    r = _api(client, 'post', f"/esign/requests/{req['id']}/decline", people['sita'], {'reason': 'Wrong salary figure'})
    assert r.status_code == 200 and r.json()['request']['status'] == 'declined'
    assert _sign(client, people['ram'], req['id']).status_code == 409


def test_void_stops_signing(client, people, demo):
    req = _create(client, people, demo)
    r = _api(client, 'post', f"/esign/requests/{req['id']}/void", people['hr'], {'reason': 'Sent by mistake'})
    assert r.status_code == 200 and r.json()['request']['status'] == 'voided'
    assert _sign(client, people['sita'], req['id']).status_code == 409


def test_events_are_append_only(client, people, demo):
    req = _create(client, people, demo)
    for sql in ('UPDATE signature_event SET kind = %s WHERE request_id = %s',
                'DELETE FROM signature_event WHERE request_id = %s AND kind <> %s'):
        with pytest.raises(DatabaseError, match="append-only"), transaction.atomic(), connection.cursor() as cur:
            args = ['voided', req['id']] if sql.startswith('UPDATE') else [req['id'], 'x']
            cur.execute(sql, args)


def test_draft_can_be_edited_then_sent(client, people, demo):
    draft = _create(client, people, demo, send=False)
    r = _api(client, 'put', f"/esign/requests/{draft['id']}", people['hr'], {
        'title': 'Employment agreement v2', 'signers': [{'employeeId': demo['ram'], 'placements': [BOX]}]})
    assert r.status_code == 200 and r.json()['request']['total'] == 1
    r = _api(client, 'post', f"/esign/requests/{draft['id']}/send", people['hr'])
    assert r.status_code == 200 and r.json()['request']['status'] == 'sent'
    assert SignatureRequest.objects.get(pk=draft['id']).title == 'Employment agreement v2'


def test_name_and_date_boxes_are_filled_in(client, people, demo):
    file_id = _upload(client, people['hr'], _sample_pdf())
    r = _api(client, 'post', '/esign/requests', people['hr'], {
        'fileId': file_id, 'title': 'With fields', 'send': True,
        'signers': [{'employeeId': demo['sita'], 'placements': [
            BOX, {'page': 1, 'kind': 'name', 'x': 0.1, 'y': 0.82, 'w': 0.3, 'h': 0.03},
            {'page': 1, 'kind': 'date', 'x': 0.1, 'y': 0.86, 'w': 0.2, 'h': 0.03}]}]})
    assert r.status_code == 201, r.content
    rid = r.json()['request']['id']
    # Name and date are typed by the signer (the page pre-fills them); both are required.
    assert _sign(client, people['sita'], rid, values=[{'index': 1, 'value': 'Sita Sharma'}]).status_code == 400
    r = _sign(client, people['sita'], rid, values=[{'index': 1, 'value': '  Sita   Sharma '}, {'index': 2, 'value': '12 Mangsir 2083'}])
    assert r.json()['request']['status'] == 'completed', r.content
    assert SignatureRequest.objects.get(pk=rid).signers.get().field_values == [None, 'Sita Sharma', '12 Mangsir 2083']
    data = _api(client, 'get', f'/esign/requests/{rid}/signed', people['hr']).content
    report = esign_pdf.signature_report(data)
    assert len(report) == 1 and report[0]['intact']       # name and date are page content, not extra signatures


def test_name_box_alone_is_not_enough_to_send(client, people, demo):
    file_id = _upload(client, people['hr'], _sample_pdf())
    r = _api(client, 'post', '/esign/requests', people['hr'], {
        'fileId': file_id, 'title': 'x', 'send': True,
        'signers': [{'employeeId': demo['sita'], 'placements': [{**BOX, 'kind': 'name'}]}]})
    assert r.status_code == 400


def test_bulk_send_gives_each_employee_their_own_copy_with_a_countersigner(client, people, demo, login_as):
    from hajiri.db.models import Employee
    nobody = Employee.objects.create(company_id=demo['company_id'], emp_code='E099', name_en='No Login')
    hr_emp = Employee.objects.create(company_id=demo['company_id'], emp_code='E098', name_en='Hari HR')
    countersigner = login_as(['hr'], employee_id=str(hr_emp.id))
    file_id = _upload(client, people['hr'], _sample_pdf())
    r = _api(client, 'post', '/esign/bulk', people['hr'], {
        'fileId': file_id, 'title': 'Code of conduct', 'employeeIds': [demo['sita'], demo['ram'], str(nobody.id)],
        'placements': [BOX], 'countersigner': {'employeeId': str(hr_emp.id), 'placements': [{**BOX, 'x': 0.55}]}})
    assert r.status_code == 201, r.content
    out = r.json()
    assert out['created'] == 2 and [s['employeeId'] for s in out['skipped']] == [str(nobody.id)]

    rows = _api(client, 'get', '/esign/requests', people['hr'], None)
    batch = [x for x in rows.json()['requests'] if x['batchId'] == out['batchId']]
    assert len(batch) == 2 and all(x['total'] == 2 and x['sequential'] for x in batch)
    # Separate copies: different files with the same content.
    reqs = SignatureRequest.objects.filter(batch_id=out['batchId'])
    assert len({r.original_file_id for r in reqs}) == 2 and len({r.original_sha256 for r in reqs}) == 1

    # Sita signs her copy; the countersigner then signs it; Ram's copy is unaffected.
    sita_req = next(x['id'] for x in batch if x['signers'][0]['employeeId'] == demo['sita'])
    assert _api(client, 'get', '/esign/mine', countersigner).json()['requests'][0]['me']['myTurn'] is False
    assert _sign(client, people['sita'], sita_req).status_code == 200
    assert _sign(client, countersigner, sita_req).json()['request']['status'] == 'completed'
    ram_req = next(x['id'] for x in batch if x['id'] != sita_req)
    assert _api(client, 'get', f'/esign/requests/{ram_req}', people['hr']).json()['request']['status'] == 'sent'

    assert _api(client, 'post', f"/esign/batches/{out['batchId']}/remind", people['hr']).json()['reminded'] == 1
    v = _api(client, 'post', f"/esign/batches/{out['batchId']}/void", people['hr'], {'reason': 'Replaced'})
    assert v.json()['voided'] == 1        # only Ram's open copy; the completed one stays completed


def test_text_fields_required_and_optional(client, people, demo):
    file_id = _upload(client, people['hr'], _sample_pdf())
    r = _api(client, 'post', '/esign/requests', people['hr'], {
        'fileId': file_id, 'title': 'Details', 'send': True,
        'signers': [{'employeeId': demo['sita'], 'placements': [
            BOX, {'page': 0, 'kind': 'text', 'label': 'Employee ID', 'x': 0.1, 'y': 0.2, 'w': 0.3, 'h': 0.03},
            {'page': 0, 'kind': 'text', 'label': 'Remarks', 'required': False, 'x': 0.1, 'y': 0.3, 'w': 0.3, 'h': 0.03}]}]})
    rid = r.json()['request']['id']
    assert 'Employee ID' in _sign(client, people['sita'], rid, values=[]).json()['error']
    assert _sign(client, people['sita'], rid, values=[{'index': 0, 'value': 'x'}]).status_code == 400   # a signature box
    r = _sign(client, people['sita'], rid, values=[{'index': 1, 'value': 'NS-0042'}])
    assert r.status_code == 200 and r.json()['request']['status'] == 'completed'


def test_saved_signature_is_per_person_and_private(client, people, demo):
    assert _api(client, 'get', '/esign/my-signature', people['sita']).json()['signature'] is None
    r = _api(client, 'put', '/esign/my-signature', people['sita'], {'signature': _signature_png()})
    assert r.status_code == 200 and r.json()['signature'].startswith('data:image/png;base64,')
    # Stored encrypted, not as the PNG.
    from hajiri.db.models import SavedSignature
    row = SavedSignature.objects.get(user_id=people['sita'].user_id)
    assert b'PNG' not in bytes(row.image_enc)
    # Nobody else sees it.
    assert _api(client, 'get', '/esign/my-signature', people['ram']).json()['signature'] is None
    # Only PNGs.
    bad = _api(client, 'put', '/esign/my-signature', people['sita'], {'signature': 'data:image/jpeg;base64,/9j/4AAQ'})
    assert bad.status_code == 400
    assert _api(client, 'delete', '/esign/my-signature', people['sita']).json()['signature'] is None
    assert not SavedSignature.objects.filter(user_id=people['sita'].user_id).exists()


def test_every_field_type_with_initials_on_every_page(client, people, demo):
    """Initials on both pages, two signature boxes, and every kind of field: one digital signature per signer, the
    rest drawn into the pages; numbers, emails, dropdowns and ticks are checked."""
    file_id = _upload(client, people['hr'], _sample_pdf(2))
    f = lambda **kw: {'x': 0.1, 'y': 0.1, 'w': 0.3, 'h': 0.03, 'page': 0, **kw}  # noqa: E731
    placements = [
        BOX, {**BOX, 'page': 0},                                              # 0, 1 signatures
        f(kind='initials', y=0.9, w=0.08, h=0.04), f(kind='initials', page=1, y=0.9, w=0.08, h=0.04),   # 2, 3
        f(kind='email', y=0.2),                                               # 4
        f(kind='number', label='Salary', y=0.25),                             # 5
        f(kind='checkbox', label='I have read the policy', y=0.3, w=0.03, h=0.02),   # 6
        f(kind='select', label='Shirt size', options=['S', 'M', 'L'], y=0.35),       # 7
        f(kind='checkbox', label='Newsletter', required=False, y=0.4, w=0.03, h=0.02),  # 8
    ]
    r = _api(client, 'post', '/esign/requests', people['hr'], {
        'fileId': file_id, 'title': 'All fields', 'send': True,
        'signers': [{'employeeId': demo['sita'], 'placements': placements}]})
    assert r.status_code == 201, r.content
    rid = r.json()['request']['id']
    good = [{'index': 4, 'value': 'sita@example.com'}, {'index': 5, 'value': '45,000'},
            {'index': 6, 'value': 'true'}, {'index': 7, 'value': 'M'}, {'index': 8, 'value': ''}]

    def with_(i, v):
        return [x if x['index'] != i else {'index': i, 'value': v} for x in good]

    assert 'initials' in _sign(client, people['sita'], rid, values=good).json()['error'].lower()   # none sent
    ini = _signature_png()
    for bad, word in ((with_(5, 'lots'), 'number'), (with_(4, 'not-an-email'), 'email'),
                      (with_(7, 'XL'), 'Shirt size'), (with_(6, ''), 'I have read the policy')):
        res = _sign(client, people['sita'], rid, values=bad, initials=ini)
        assert res.status_code == 400 and word in res.json()['error'], (word, res.content)

    r = _sign(client, people['sita'], rid, values=good, initials=ini)
    assert r.status_code == 200 and r.json()['request']['status'] == 'completed', r.content
    signer = SignatureRequest.objects.get(pk=rid).signers.get()
    assert signer.initials_file_id is not None
    assert signer.field_values == [None, None, None, None, 'sita@example.com', '45,000', 'true', 'M', None]
    data = _api(client, 'get', f'/esign/requests/{rid}/signed', people['hr']).content
    report = esign_pdf.signature_report(data)
    assert len(report) == 1 and report[0]['intact']          # one digital signature for Sita, however many boxes


def test_field_settings_are_checked_when_sending(client, people, demo):
    file_id = _upload(client, people['hr'], _sample_pdf())
    bad = {'page': 0, 'kind': 'select', 'label': 'Size', 'options': ['Only one'], 'x': 0.1, 'y': 0.1, 'w': 0.2, 'h': 0.03}
    r = _api(client, 'post', '/esign/requests', people['hr'], {
        'fileId': file_id, 'title': 'x', 'signers': [{'employeeId': demo['sita'], 'placements': [BOX, bad]}]})
    assert r.status_code == 400
    many = [{**BOX, 'kind': 'initials', 'w': 0.05, 'h': 0.03}] * 150 + [BOX]       # long contracts: many boxes fit
    r = _api(client, 'post', '/esign/requests', people['hr'], {
        'fileId': file_id, 'title': 'Long', 'signers': [{'employeeId': demo['sita'], 'placements': many}]})
    assert r.status_code == 201, r.content


def test_send_again_makes_a_fresh_draft_from_a_finished_document(client, people, demo):
    file_id = _upload(client, people['hr'], _sample_pdf())
    fields = [BOX, {'page': 0, 'kind': 'text', 'label': 'Employee ID', 'x': 0.1, 'y': 0.2, 'w': 0.3, 'h': 0.03}]
    r = _api(client, 'post', '/esign/requests', people['hr'], {
        'fileId': file_id, 'title': 'Offer letter', 'message': 'Please sign', 'send': True, 'sequential': True,
        'signers': [{'employeeId': demo['sita'], 'placements': fields}, {'employeeId': demo['ram'], 'placements': [BOX]}]})
    rid = r.json()['request']['id']
    # Still out for signing: it cannot be copied yet; only HR may copy.
    assert _api(client, 'post', f'/esign/requests/{rid}/send-again', people['hr']).status_code == 409
    assert _api(client, 'post', f'/esign/requests/{rid}/void', people['hr'], {'reason': 'Wrong salary'}).status_code == 200
    assert _api(client, 'post', f'/esign/requests/{rid}/send-again', people['sita']).status_code in (403, 404)

    r = _api(client, 'post', f'/esign/requests/{rid}/send-again', people['hr'])
    assert r.status_code == 201, r.content
    new = r.json()['request']
    assert new['id'] != rid and new['status'] == 'draft' and new['title'] == 'Offer letter' and new['sequential']
    assert [s['employeeId'] for s in new['signers']] == [demo['sita'], demo['ram']]
    assert new['signers'][0]['placements'][1]['label'] == 'Employee ID'
    old, copy = SignatureRequest.objects.get(pk=rid), SignatureRequest.objects.get(pk=new['id'])
    assert old.status == 'voided'                                        # the old one stays as it was
    assert copy.original_file_id != old.original_file_id and copy.original_sha256 == old.original_sha256
    assert _api(client, 'post', f"/esign/requests/{new['id']}/send", people['hr']).json()['request']['status'] == 'sent'


def _template_id(client, hr, code):
    rows = _api(client, 'get', '/documents/templates', hr).json()
    rows = rows if isinstance(rows, list) else rows.get('templates', rows)
    return next(t['id'] for t in rows if t['code'] == code)


def test_letter_becomes_a_signing_draft_and_hr_places_the_fields(client, people, demo):
    """A template, or a letter written in the editor (formatted HTML with detail chips), becomes a draft PDF with the
    employee's details filled in; HR places the fields; rebuilding keeps the reference number; then both sign."""
    hr = people['hr']
    appt = _template_id(client, hr, 'appointment')
    r = _api(client, 'post', '/esign/from-letter', hr, {'templateId': appt, 'employeeId': demo['sita'],
                                                        'signatoryEmployeeId': demo['ram']})
    assert r.status_code == 201, r.content
    out = r.json()
    req = out['request']
    assert req['status'] == 'draft' and req['sequential'] and req['title'].startswith('Letter of appointment')
    assert [s['employeeId'] for s in req['signers']] == [demo['ram'], demo['sita']]
    assert all(s['placements'] == [] for s in req['signers'])       # no automatic boxes: HR places the fields
    ref = out['refNo']

    # Unknown details are refused, in plain text or as editor chips.
    for body in ('Dear {{employee.nmae}}', '<p>Dear <span data-field="employee.nmae">x</span></p>'):
        bad = _api(client, 'post', '/esign/from-letter', hr, {'templateId': appt, 'employeeId': demo['sita'], 'body': body})
        assert bad.status_code == 400 and 'employee.nmae' in bad.json()['error']
    # A blank letter (written or imported from Word) needs a subject and some words.
    assert _api(client, 'post', '/esign/from-letter', hr, {'employeeId': demo['sita'], 'subject': 'x',
                                                           'body': '<p> </p>'}).status_code == 400

    # Rebuild the same draft from a letter written in the editor: same reference number.
    html = ('<h2>Welcome</h2><p>Dear <span data-field="employee.name">Employee full name</span>,</p>'
            '<p style="text-align: justify">You join as <strong><span data-field="designation">x</span></strong>.</p>'
            '<script>alert(1)</script><p>______________________________<br>Signature</p>')
    r = _api(client, 'post', '/esign/from-letter', hr, {
        'templateId': None, 'subject': 'Welcome letter', 'body': html, 'employeeId': demo['sita'],
        'signatoryEmployeeId': demo['ram'], 'draftId': req['id']})
    assert r.status_code == 201, r.content
    assert r.json()['refNo'] == ref and r.json()['request']['id'] == req['id']
    assert r.json()['request']['title'].startswith('Welcome letter')

    # The PDF preview works without an employee (details show their names) and with one.
    for emp in (None, demo['sita']):
        p = _api(client, 'post', '/esign/letter-preview', hr, {'subject': 'Welcome', 'body': html, 'employeeId': emp})
        assert p.status_code == 200 and p.content.startswith(b'%PDF')

    # HR places the fields (as the editor would) and sends; both sign.
    upd = _api(client, 'put', f"/esign/requests/{req['id']}", hr, {
        'title': 'Welcome letter', 'sequential': True, 'send': True,
        'signers': [{'employeeId': demo['ram'], 'placements': [BOX | {'page': 0}]},
                    {'employeeId': demo['sita'], 'placements': [BOX | {'page': 0, 'y': 0.5},
                                                                {'page': 0, 'kind': 'date', 'x': 0.1, 'y': 0.62, 'w': 0.2, 'h': 0.03}]}]})
    assert upd.status_code == 200, upd.content
    assert _sign(client, people['ram'], req['id']).status_code == 200
    done = _sign(client, people['sita'], req['id'], values=[{'index': 1, 'value': '14 Mangsir 2083'}])
    assert done.json()['request']['status'] == 'completed', done.content


def test_people_sign_fill_or_get_a_copy_in_order_and_hr_fills_first(client, people, demo, login_as):
    """Ram fills in (no signature), then Sita signs, and HR gets a copy; HR's own text, tick and logo are printed into
    the PDF when it is sent. Only signers get a digital signature; the copy-only person never acts."""
    from hajiri.db.models import Employee
    hr_emp = Employee.objects.create(company_id=demo['company_id'], emp_code='E097', name_en='Hari Viewer')
    viewer = login_as(['employee'], employee_id=str(hr_emp.id))
    file_id = _upload(client, people['hr'], _sample_pdf(1))
    text = {'page': 0, 'kind': 'text', 'label': 'Employee ID', 'x': 0.1, 'y': 0.2, 'w': 0.3, 'h': 0.03}
    logo = _signature_png()
    r = _api(client, 'post', '/esign/requests', people['hr'], {
        'fileId': file_id, 'title': 'Joining form', 'sequential': True, 'send': True,
        'signers': [{'employeeId': demo['ram'], 'role': 'fill', 'placements': [text]},
                    {'employeeId': demo['sita'], 'role': 'sign', 'placements': [{**BOX, 'page': 0}]},
                    {'employeeId': str(hr_emp.id), 'role': 'view', 'placements': [text]}],
        'prefilled': [{'page': 0, 'kind': 'text', 'label': 'Site', 'value': 'Hetauda', 'x': 0.5, 'y': 0.1, 'w': 0.3, 'h': 0.03},
                      {'page': 0, 'kind': 'checkbox', 'value': 'true', 'x': 0.5, 'y': 0.15, 'w': 0.03, 'h': 0.02},
                      {'page': 0, 'kind': 'image', 'value': logo, 'x': 0.75, 'y': 0.02, 'w': 0.15, 'h': 0.06}]})
    assert r.status_code == 201, r.content
    req = r.json()['request']
    assert req['total'] == 2 and [s['role'] for s in req['signers']] == ['fill', 'sign', 'view']
    assert req['signers'][2]['placements'] == []                     # a copy has no fields
    stored = SignatureRequest.objects.get(pk=req['id'])
    assert len(stored.prefilled) == 3
    orig = _api(client, 'get', f"/esign/requests/{req['id']}/original", people['hr']).content
    assert orig != _sample_pdf(1) and hashlib.sha256(orig).hexdigest() == stored.original_sha256   # HR's fields printed in

    # Order: Ram fills first; Sita waits; the copy-only person cannot act.
    assert _sign(client, people['sita'], req['id']).status_code == 409
    assert _sign(client, viewer, req['id']).status_code == 409
    mine = _api(client, 'get', '/esign/mine', viewer).json()['requests']
    assert mine and mine[0]['me']['role'] == 'view' and mine[0]['me']['myTurn'] is False
    body = {'consent': True, 'password': PW, 'values': [{'index': 0, 'value': 'NS-0042'}]}   # no signature: fills only
    assert _api(client, 'post', f"/esign/requests/{req['id']}/sign", people['ram'], body).status_code == 200
    done = _sign(client, people['sita'], req['id'])
    assert done.json()['request']['status'] == 'completed', done.content
    data = _api(client, 'get', f"/esign/requests/{req['id']}/signed", people['hr']).content
    assert len(esign_pdf.signature_report(data)) == 1                 # only Sita signed digitally
    assert _api(client, 'get', f"/esign/requests/{req['id']}/signed", viewer).status_code == 200   # the copy opens


def test_company_title_radio_note_and_attachment_fields(client, people, demo):
    """Part 2 fields: company and job title fill in from the record, a radio choice, a note to the signer (never
    filled), and an attachment the signer uploads first (HR downloads it after; others cannot)."""
    from hajiri.db.models import Employee
    Employee.objects.filter(pk=demo['sita']).update(designation='Site Engineer')
    file_id = _upload(client, people['hr'], _sample_pdf(1))
    f = lambda **kw: {'x': 0.1, 'y': 0.1, 'w': 0.3, 'h': 0.03, 'page': 0, **kw}  # noqa: E731
    placements = [
        {**BOX, 'page': 0},                                                    # 0 signature
        f(kind='company', y=0.2), f(kind='title', y=0.25),                     # 1, 2
        f(kind='radio', label='Shift', options=['Day', 'Night'], y=0.3),       # 3
        f(kind='note', note='Attach a clear copy of both sides.', y=0.35),     # 4
        f(kind='attachment', label='Citizenship', y=0.4),                      # 5
    ]
    bad = [*placements[:3], f(kind='radio', label='Shift', options=['Day'], y=0.3)]
    assert _api(client, 'post', '/esign/requests', people['hr'], {
        'fileId': file_id, 'title': 'x', 'signers': [{'employeeId': demo['sita'], 'placements': bad}]}).status_code == 400
    r = _api(client, 'post', '/esign/requests', people['hr'], {
        'fileId': file_id, 'title': 'Joining form', 'send': True,
        'signers': [{'employeeId': demo['sita'], 'placements': placements}]})
    assert r.status_code == 201, r.content
    rid = r.json()['request']['id']
    me = _api(client, 'get', f'/esign/requests/{rid}', people['sita']).json()['request']['me']
    assert me['facts']['jobTitle'] == 'Site Engineer' and me['facts']['company']
    assert me['placements'][4]['note'] == 'Attach a clear copy of both sides.' and me['placements'][4]['required'] is False

    # The file goes first; a wrong field, a wrong type, or someone else cannot add one.
    pdf_url = 'data:application/pdf;base64,' + base64.b64encode(_sample_pdf(1)).decode()
    up = lambda who, **kw: _api(client, 'post', f'/esign/requests/{rid}/attachments', who,  # noqa: E731
                                {'index': 5, 'filename': 'citizenship.pdf', 'dataUrl': pdf_url, **kw})
    assert up(people['sita'], index=3).status_code == 400
    assert up(people['sita'], dataUrl='data:text/plain;base64,aGVsbG8=').status_code == 400
    assert up(people['ram']).status_code == 404
    res = up(people['sita'])
    assert res.status_code == 201, res.content
    fid = res.json()['fileId']

    base = [{'index': 3, 'value': 'Night'}]
    assert 'Citizenship' in _sign(client, people['sita'], rid, values=base).json()['error']           # required
    assert _sign(client, people['sita'], rid, values=[*base, {'index': 4, 'value': 'x'}, {'index': 5, 'value': fid}]).status_code == 400
    assert 'Shift' in _sign(client, people['sita'], rid, values=[{'index': 3, 'value': 'Evening'}, {'index': 5, 'value': fid}]).json()['error']
    r = _sign(client, people['sita'], rid, values=[*base, {'index': 5, 'value': fid}])
    assert r.status_code == 200 and r.json()['request']['status'] == 'completed', r.content
    s = SignatureRequest.objects.get(pk=rid).signers.get()
    assert s.field_values[1] and s.field_values[2] == 'Site Engineer' and s.field_values[3] == 'Night'
    assert s.field_values[4] is None and s.field_values[5] == {'file': fid, 'name': 'citizenship.pdf'}

    path = f'/esign/requests/{rid}/attachments/{s.id}/5'
    got = _api(client, 'get', path, people['hr'])
    assert got.status_code == 200 and got.content.startswith(b'%PDF')
    assert _api(client, 'get', path, people['ram']).status_code == 404
    assert _api(client, 'get', f'/esign/requests/{rid}/attachments/{s.id}/3', people['hr']).status_code == 404
    data = _api(client, 'get', f'/esign/requests/{rid}/signed', people['hr']).content
    assert esign_pdf.signature_report(data)[0]['intact']


def test_saved_fields_are_kept_per_company_for_hr(client, people, demo):
    fields = [{'name': 'Citizenship copy', 'kind': 'attachment', 'label': 'Citizenship', 'w': 0.3, 'h': 0.03},
              {'name': 'Shift', 'kind': 'radio', 'label': 'Shift', 'options': [' Day ', 'Night'], 'w': 0.2, 'h': 0.03}]
    r = _api(client, 'put', '/esign/saved-fields', people['hr'], {'fields': fields})
    assert r.status_code == 200, r.content
    assert r.json()['fields'][1]['options'] == ['Day', 'Night']
    assert _api(client, 'get', '/esign/saved-fields', people['hr']).json()['fields'][0]['name'] == 'Citizenship copy'
    assert _api(client, 'get', '/esign/saved-fields', people['sita']).status_code == 403
    assert _api(client, 'put', '/esign/saved-fields', people['hr'],
                {'fields': [{**fields[1], 'options': ['Only']}]}).status_code == 400
    assert _api(client, 'put', '/esign/saved-fields', people['hr'],
                {'fields': [{'name': 'Sig', 'kind': 'signature', 'w': 0.2, 'h': 0.05}]}).status_code == 400
