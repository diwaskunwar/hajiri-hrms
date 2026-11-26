"""
Segregation of duties: an HR, payroll or attendance user (or an administrator) never uses those powers on
their own record. Ram (DEMO E002) is also an HR user here; every call below targets his own employee record and was
accepted before the fix.
"""
from __future__ import annotations

import base64
import json
from datetime import timedelta

import pytest
from django.test import Client

from hajiri.core.clock import npt_today
from hajiri.db.models import DocumentCategory, LeaveType
from tests.support.sql import one
from tests.web.factories import set_safeguards

PDF = 'data:application/pdf;base64,' + base64.b64encode(b'%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF').decode()


def call(method, login, path, body=None):
    c = Client()
    kw = {'HTTP_AUTHORIZATION': f'Bearer {login.token}'}
    if method == 'get':
        r = c.get(path, body or {}, **kw)
    else:
        r = getattr(c, method)(path, json.dumps(body or {}), content_type='application/json', **kw)
    try:
        r.body = r.json()
    except ValueError:
        r.body = {}
    return r


@pytest.fixture
def w(demo, login_as):
    set_safeguards(demo['company_id'], maker_checker=False, separate_approver=False)
    return {'demo': demo, 'me': login_as(['hr'], demo['ram']), 'admin': login_as(['admin']), 'hr2': login_as(['hr']),
            'ram': demo['ram'], 'sita': demo['sita']}


def test_hr_cannot_change_their_own_employee_record_profile_or_career(w):
    me, ram = w['me'], w['ram']
    r = call('patch', me, f'/api/v1/employees/{ram}', {'grade': 'G9-self'})
    assert r.status_code == 403 and 'another HR user must change your own employee record' in r.body['error']
    bank = {'bankCode': 'NABIL', 'bankBranch': 'Kathmandu', 'bankAccount': '0101010101'}
    assert call('put', me, f'/api/v1/people/{ram}/profile/bank', bank).status_code == 403
    career = {'kind': 'grade_change', 'effectiveDate': npt_today().isoformat(), 'details': {'grade': 'G9'}}
    assert call('post', me, f'/api/v1/people/{ram}/career', career).status_code == 403
    # Someone else in HR still can (the grade itself changes through a career event, not the record).
    assert call('patch', w['hr2'], f'/api/v1/employees/{ram}', {'phone': '9800000099'}).status_code == 200
    assert call('put', w['hr2'], f'/api/v1/people/{ram}/profile/bank', bank).status_code == 200


def test_hr_cannot_touch_their_own_pay_tax_or_leave(w, demo):
    me, ram = w['me'], w['ram']
    std = call('get', w['hr2'], '/api/v1/payroll/structures').body['structures'][0]['versions'][0]['id']
    r = call('post', me, '/api/v1/payroll/assignments', {'employeeId': ram, 'structureVersionId': std, 'from': '2026-07-17',
                                                         'baseAmounts': {'BASIC': '900000.00'}})
    assert r.status_code == 403 and r.body['error'] == 'another HR or payroll user must set your own salary'
    assert call('post', me, '/api/v1/payroll/optimum-cit/apply', {'employeeId': ram, 'monthlyCit': '20000.00'}).status_code == 403
    assert call('post', me, '/api/v1/payroll/loans', {'employeeId': ram, 'kind': 'advance', 'principal': '50000.00', 'emi': '5000.00',
                                                      'startBsYear': 2083, 'startBsMonth': 8}).status_code == 403
    assert call('post', me, f'/api/v1/payroll/declarations/{ram}/verify', {'fiscalYearStart': 2083, 'decision': 'verified'}).status_code == 403
    home = LeaveType.objects.for_company(demo['company_id']).get(code='HOME')
    r = call('post', me, '/api/v1/leave/adjust', {'employeeId': ram, 'leaveTypeId': str(home.id), 'deltaDays': 30, 'reason': 'self top-up'})
    assert r.status_code == 403 and r.body['error'] == 'another HR user must adjust your own leave balance'
    ok = call('post', w['hr2'], '/api/v1/leave/adjust', {'employeeId': ram, 'leaveTypeId': str(home.id), 'deltaDays': 1, 'reason': 'correction'})
    assert ok.status_code == 201


def test_hr_cannot_undo_an_exit_recorded_against_them(w):
    me, ram = w['me'], w['ram']
    x = call('post', w['admin'], '/api/v1/lifecycle/exits', {'employeeId': ram, 'kind': 'termination', 'lastWorkingDay': npt_today().isoformat()})
    assert x.status_code == 201
    xid = x.body['id']
    assert call('patch', me, f'/api/v1/lifecycle/exits/{xid}', {'voluntary': True}).status_code == 403
    assert call('post', me, f'/api/v1/lifecycle/exits/{xid}/cancel', {'reason': 'not leaving'}).status_code == 403
    assert call('post', me, f'/api/v1/lifecycle/exits/{xid}/complete', {}).status_code == 403
    assert one('SELECT status, voluntary FROM employee_exit WHERE id = %s', [xid]) == {'status': 'accepted', 'voluntary': False}


def test_hr_never_sees_or_handles_the_disciplinary_case_about_them(w):
    me, ram = w['me'], w['ram']
    case = call('post', w['admin'], '/api/v1/relations/disciplinary', {'employeeId': ram, 'category': 'conduct',
                                                                       'incidentDate': npt_today().isoformat(), 'incident': 'Investigation notes'})
    cid = case.body['id']
    listed = call('get', me, '/api/v1/relations/disciplinary').body['cases']
    assert cid not in [k['id'] for k in listed]
    assert call('get', me, f'/api/v1/relations/disciplinary/{cid}').status_code == 404
    assert call('post', me, f'/api/v1/relations/disciplinary/{cid}/withdraw', {'reason': 'no case to answer'}).status_code == 404
    assert call('post', me, f'/api/v1/relations/disciplinary/{cid}/show-cause',
                {'text': 'Explain', 'responseDue': npt_today().isoformat()}).status_code == 404
    # Once HR asks him to respond, he sees the employee view only (no HR fields).
    # Seven days to respond, as the Labour Act gives (Sec 135).
    call('post', w['hr2'], f'/api/v1/relations/disciplinary/{cid}/show-cause',
         {'text': 'Please explain', 'responseDue': (npt_today() + timedelta(days=7)).isoformat()})
    view = call('get', me, f'/api/v1/relations/disciplinary/{cid}')
    assert view.status_code == 200 and view.body['case']['exitId'] is None and view.body['case']['stageLetter'] is None
    assert one('SELECT status FROM disciplinary_case WHERE id = %s', [cid])['status'] == 'show_cause'


def test_hr_uploads_to_their_own_record_are_not_self_verified_and_no_self_letters(w, demo):
    from hajiri.files import service as files
    me, ram = w['me'], w['ram']
    cat = DocumentCategory.objects.for_company(demo['company_id']).filter(active=True, expiry_required=False).first()
    fid = files.upload(me.user, {'purpose': 'employee_document', 'filename': 'doc.pdf', 'dataUrl': PDF})['id']
    r = call('post', me, f'/api/v1/documents/employee/{ram}', {'categoryId': str(cat.id), 'title': 'Self doc', 'fileId': fid})
    assert r.status_code == 201
    assert one('SELECT status, verified_by FROM employee_document WHERE id = %s', [r.body['id']]) == {'status': 'pending', 'verified_by': None}
    tpl = call('get', w['hr2'], '/api/v1/documents/templates').body['templates'][0]['id']
    issued = call('post', me, '/api/v1/documents/letters', {'templateId': tpl, 'employeeId': ram, 'allowMissing': True})
    assert issued.status_code == 403


def test_an_admin_cannot_add_punches_to_their_own_attendance(demo, login_as):
    admin_ram = login_as(['admin'], demo['ram'])
    r = call('post', admin_ram, '/api/v1/punch/manual', {'employeeId': demo['ram'], 'localDate': npt_today().isoformat(), 'time': '09:00',
                                                         'direction': 'in', 'reason': 'forgot card'})
    assert r.status_code == 403 and r.body['error'] == 'someone else must add punches to your own attendance'
