"""Issue a letter without a template: a blank letter or an uploaded Word file, typed and edited by HR."""
from __future__ import annotations

import json

from django.test import Client

from tests.support.sql import one


def _post(login, path, body):
    r = Client().post(path, json.dumps(body), content_type='application/json',
                      HTTP_AUTHORIZATION=f'Bearer {login.token}')
    return r.status_code, r.json()


def test_a_blank_letter_is_issued_with_its_own_text_and_details(demo, login_as):
    hr = login_as(['hr'])
    body = '<p>Dear <span data-field="employee.name"></span>,</p><p>Welcome to the team.</p>'
    code, out = _post(hr, '/api/v1/documents/templates/preview', {'employeeId': demo['sita'], 'subject': 'Welcome', 'body': body})
    assert code == 200 and 'Welcome to the team' in out['html'] and out['unknown'] == []

    code, out = _post(hr, '/api/v1/documents/letters',
                      {'employeeId': demo['sita'], 'subject': 'Welcome', 'body': body, 'allowMissing': True})
    assert code == 201, out
    row = one('SELECT template_id, template_code, subject, html FROM issued_letter WHERE id = %s', [out['id']])
    assert row['template_id'] is None and row['template_code'] == 'custom' and row['subject'] == 'Welcome'
    assert 'Welcome to the team' in row['html'] and 'data-field' not in row['html']


def test_a_letter_without_a_template_needs_a_subject_and_text(demo, login_as):
    hr = login_as(['hr'])
    code, _ = _post(hr, '/api/v1/documents/letters', {'employeeId': demo['sita'], 'subject': '', 'body': '<p>x</p>'})
    assert code == 400
    code, _ = _post(hr, '/api/v1/documents/letters', {'employeeId': demo['sita'], 'subject': 'Hi', 'body': ''})
    assert code == 400
