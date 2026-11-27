"""Talent over the API: the pre-boarding link (offer accepted with a typed signature, details and documents, applied
at hire), onboarding tasks that need an upload or an acknowledgement, the onboarding buddy, the KPI library per job
family, the 9-box and hiring analytics."""
import base64
import io
from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.utils import timezone
from PIL import Image

from hajiri.core.clock import npt_today
from hajiri.core.crypto import field_cipher
from hajiri.db.models import (
    Designation, Employee, EmployeeDocument, EmployeeEmergencyContact, HiringApplication, HiringCandidate, HiringJob, HiringOffer,
    JobFamily, LifecycleCase, LifecycleTask, PerfCycle, PerfReview, PreboardingInvite,
)
from tests.core.fixtures import bearer

pytestmark = pytest.mark.django_db


def _api(client, method, path, who=None, body=None):
    fn = getattr(client, method)
    kw = bearer(who.token) if who else {}
    if body is not None:
        return fn(f'/api/v1{path}', body, content_type='application/json', **kw)
    return fn(f'/api/v1{path}', **kw)


def _png() -> str:
    buf = io.BytesIO()
    Image.new('RGB', (40, 50), (200, 180, 160)).save(buf, 'PNG')
    return 'data:image/png;base64,' + base64.b64encode(buf.getvalue()).decode()


@pytest.fixture
def tw(demo, login_as):
    c = demo['company_id']
    job = HiringJob.objects.create(company_id=c, title='Machine operator', status='open', stages=['Applied', 'Interview', 'Offer', 'Hired'],
                                   published_at=timezone.now() - timedelta(days=20))
    cand = HiringCandidate.objects.create(company_id=c, name='Gita Rai', email='gita@example.test', phone='9800000000')
    app = HiringApplication.objects.create(company_id=c, job=job, candidate=cand, stage='Offer', furthest_stage=2, source='referral')
    offer = HiringOffer.objects.create(company_id=c, application=app, designation='Machine operator', salary=Decimal('32000'),
                                       join_date=npt_today() + timedelta(days=10), status='approved')
    return {'c': c, 'job': job, 'app': app, 'offer': offer, 'hr': login_as(['hr']), 'emp': login_as(['employee'], employee_id=demo['sita']),
            'ram': login_as(['employee'], employee_id=demo['ram'])}


# ---------------------------------------------------------------- pre-boarding

def test_preboarding_link_accept_details_documents_and_hire(client, tw):
    r = _api(client, 'post', f"/hiring/offers/{tw['offer'].pk}/preboarding", tw['hr'])
    assert r.status_code == 201, r.content
    token = r.json()['path'].rsplit('/', 1)[1]
    assert PreboardingInvite.objects.get().token_hash != token          # only the hash is stored

    p = _api(client, 'get', f'/public/preboarding/{token}').json()      # not signed in
    assert p['candidate'] == 'Gita Rai' and p['status'] == 'sent' and 'Machine operator' in p['letterHtml']
    assert _api(client, 'get', '/public/preboarding/not-a-real-token').status_code == 404
    assert _api(client, 'put', f'/public/preboarding/{token}/details', body={'pan': '123456789'}).status_code == 409   # accept first

    bad = _api(client, 'post', f'/public/preboarding/{token}/respond', body={'response': 'accept', 'typedName': 'Gita'})
    assert bad.status_code == 400
    ok = _api(client, 'post', f'/public/preboarding/{token}/respond', body={'response': 'accept', 'typedName': '  gita   RAI '})
    assert ok.status_code == 200 and ok.json()['status'] == 'accepted'
    tw['offer'].refresh_from_db()
    assert tw['offer'].status == 'accepted'
    inv = PreboardingInvite.objects.get()
    assert inv.accepted_name == 'gita   RAI' and len(inv.letter_sha256) == 64

    details = {'dob': '1999-04-02', 'gender': 'female', 'personalPhone': '9811111111', 'pan': '987654321',
               'bank': {'bankName': 'NABIL', 'branch': 'Biratnagar', 'accountNo': '0011223344556'},
               'emergencyContact': {'name': 'Hari Rai', 'relation': 'Father', 'phone': '9822222222'},
               'permanentAddress': {'district': 'Morang', 'municipality': 'Biratnagar', 'ward': 5},
               'citizenshipNo': '05-01-76-12345'}
    r = _api(client, 'put', f'/public/preboarding/{token}/details', body=details)
    assert r.status_code == 200, r.content
    assert r.json()['status'] == 'submitted' and r.json()['details']['pan'] == '987654321'
    inv.refresh_from_db()
    assert b'987654321' not in bytes(inv.details_enc)                    # encrypted at rest
    r = _api(client, 'post', f'/public/preboarding/{token}/files', body={'kind': 'photo', 'filename': 'me.png', 'dataUrl': _png()})
    assert r.status_code == 200, r.content
    assert [f['kind'] for f in r.json()['files']] == ['photo']

    hr_view = _api(client, 'get', f"/hiring/applications/{tw['app'].pk}/preboarding", tw['hr']).json()['invites'][0]
    assert hr_view['details']['bank']['accountNo'] == '0011223344556' and hr_view['files'][0]['label'] == 'Passport-size photo'
    f = _api(client, 'get', f"/hiring/preboarding/{hr_view['id']}/files/{hr_view['files'][0]['fileId']}", tw['hr'])
    assert f.status_code == 200 and f['Content-Type'] == 'image/png'

    # Hiring applies it all to the new employee.
    r = _api(client, 'post', f"/hiring/applications/{tw['app'].pk}/hire", tw['hr'], {'empCode': 'E900'})
    assert r.status_code in (200, 201), r.content
    e = Employee.objects.get(emp_code='E900')
    assert str(e.dob) == '1999-04-02' and e.gender == 'female' and e.bank_account_last4 == '4556'
    assert field_cipher().decrypt(bytes(e.pan_enc), f'employee:{e.pk}:pan') == '987654321'
    assert field_cipher().decrypt(bytes(e.bank_account_enc), f'employee:{e.pk}:bank') == '0011223344556'
    assert e.permanent_address['district'] == 'Morang'
    assert EmployeeEmergencyContact.objects.get(employee=e).name == 'Hari Rai'
    doc = EmployeeDocument.objects.get(employee=e)
    assert doc.status == 'pending' and doc.title == 'Passport-size photo'
    inv.refresh_from_db()
    assert inv.applied_to_employee_id == e.pk
    assert _api(client, 'put', f'/public/preboarding/{token}/details', body=details).status_code == 409


def test_preboarding_decline_and_revoke(client, tw):
    token = _api(client, 'post', f"/hiring/offers/{tw['offer'].pk}/preboarding", tw['hr']).json()['path'].rsplit('/', 1)[1]
    # A new link replaces the first.
    token2 = _api(client, 'post', f"/hiring/offers/{tw['offer'].pk}/preboarding", tw['hr']).json()['path'].rsplit('/', 1)[1]
    assert _api(client, 'get', f'/public/preboarding/{token}').status_code == 404
    r = _api(client, 'post', f'/public/preboarding/{token2}/respond', body={'response': 'decline', 'reason': 'Took another offer'})
    assert r.json()['status'] == 'declined'
    tw['offer'].refresh_from_db()
    assert tw['offer'].status == 'declined'
    assert _api(client, 'post', f'/public/preboarding/{token2}/respond', body={'response': 'accept', 'typedName': 'Gita Rai'}).status_code == 409


def test_preboarding_needs_an_approved_offer(client, tw):
    HiringOffer.objects.filter(pk=tw['offer'].pk).update(status='pending_approval')
    assert _api(client, 'post', f"/hiring/offers/{tw['offer'].pk}/preboarding", tw['hr']).status_code == 409
    assert _api(client, 'post', f"/hiring/offers/{tw['offer'].pk}/preboarding", tw['emp']).status_code == 403


# ---------------------------------------------------------------- onboarding requirements and buddy

def test_onboarding_upload_and_acknowledge_tasks_and_buddy(client, tw, demo):
    from hajiri.lifecycle.service import start_case
    case_id = start_case(company_id=tw['c'], employee_id=demo['sita'], kind='onboarding', anchor_date=npt_today(), started_by=None)
    LifecycleTask.objects.filter(case_id=case_id).delete()
    up = _api(client, 'post', f'/lifecycle/cases/{case_id}/tasks', tw['hr'],
              {'title': 'Upload your citizenship', 'assigneeType': 'employee', 'requirement': 'upload'}).json()['task']
    ack = _api(client, 'post', f'/lifecycle/cases/{case_id}/tasks', tw['hr'],
               {'title': 'Read the code of conduct', 'assigneeType': 'employee', 'requirement': 'acknowledge'}).json()['task']
    buddy_task = _api(client, 'post', f'/lifecycle/cases/{case_id}/tasks', tw['hr'],
                      {'title': 'Show the canteen and first-aid room', 'assigneeType': 'buddy'}).json()['task']

    assert _api(client, 'patch', f"/lifecycle/tasks/{up['id']}", tw['emp'], {'status': 'done'}).status_code == 400
    f = _api(client, 'post', '/files', tw['emp'], {'purpose': 'onboarding_proof', 'filename': 'cz.png', 'dataUrl': _png()}).json()['file']
    r = _api(client, 'patch', f"/lifecycle/tasks/{up['id']}", tw['emp'], {'status': 'done', 'proofFileId': f['id']})
    assert r.status_code == 200, r.content
    assert str(LifecycleTask.objects.get(pk=up['id']).proof_file_id) == f['id']

    assert _api(client, 'patch', f"/lifecycle/tasks/{ack['id']}", tw['hr'], {'status': 'done'}).status_code == 403   # not HR's to acknowledge
    assert _api(client, 'patch', f"/lifecycle/tasks/{ack['id']}", tw['emp'], {'status': 'done'}).status_code == 200
    assert LifecycleTask.objects.get(pk=ack['id']).acknowledged_at is not None

    # Ram is named buddy: the buddy task is his.
    assert _api(client, 'patch', f"/lifecycle/tasks/{buddy_task['id']}", tw['ram'], {'status': 'done'}).status_code in (403, 404)
    assert _api(client, 'put', f'/lifecycle/cases/{case_id}/buddy', tw['hr'], {'employeeId': demo['sita']}).status_code == 400
    assert _api(client, 'put', f'/lifecycle/cases/{case_id}/buddy', tw['hr'], {'employeeId': demo['ram']}).status_code == 200
    mine = _api(client, 'get', '/lifecycle/my-tasks', tw['ram']).json()
    titles = [t['title'] for t in (mine.get('tasks') if isinstance(mine, dict) else mine)]
    assert 'Show the canteen and first-aid room' in titles
    r = _api(client, 'patch', f"/lifecycle/tasks/{buddy_task['id']}", tw['ram'], {'status': 'done'})
    assert r.status_code == 200 and r.json()['caseCompleted'] is True
    assert LifecycleCase.objects.get(pk=case_id).buddy_employee_id is not None


# ---------------------------------------------------------------- KPI library, 9-box, hiring analytics

def test_kpi_library_by_job_family(client, tw, demo):
    fam = JobFamily.objects.create(company_id=tw['c'], code='PROD', name_en='Production')
    Designation.objects.create(company_id=tw['c'], code='OPR', name_en='Operator', family=fam)
    r = _api(client, 'post', '/performance/kpis', tw['hr'], {'title': 'Scrap rate', 'familyId': str(fam.pk), 'measure': 'percent',
                                                             'defaultTarget': 2})
    assert r.status_code == 201, r.content
    _api(client, 'post', '/performance/kpis', tw['hr'], {'title': 'Sales calls', 'designation': 'Salesperson'})
    by_desig = [k['title'] for k in _api(client, 'get', '/performance/kpis?designation=Operator', tw['hr']).json()['kpis']]
    assert by_desig == ['Scrap rate']
    by_family = _api(client, 'get', f'/performance/kpis?family={fam.pk}', tw['hr']).json()['kpis']
    assert [k['title'] for k in by_family] == ['Scrap rate'] and by_family[0]['family_name'] == 'Production'


def test_nine_box(client, tw, demo):
    cyc = PerfCycle.objects.create(company_id=tw['c'], name='FY 2082/83', period_start=date(2025, 7, 17), period_end=date(2026, 7, 16))
    a = PerfReview.objects.create(cycle=cyc, company_id=tw['c'], employee_id=demo['sita'], final_rating=Decimal('4.20'))
    PerfReview.objects.create(cycle=cyc, company_id=tw['c'], employee_id=demo['ram'], manager_score=Decimal('2.80'))
    assert _api(client, 'put', f'/talent/reviews/{a.pk}/potential', tw['hr'], {'potential': 3}).status_code == 200
    assert _api(client, 'put', f'/talent/reviews/{a.pk}/potential', tw['hr'], {'potential': 5}).status_code == 400
    d = _api(client, 'get', '/talent/nine-box', tw['hr']).json()
    star = next(b for b in d['boxes'] if b['label'] == 'Star')
    assert [p['name'] for p in star['people']] == ['Sita Sharma']
    assert [(u['name'], u['missing']) for u in d['unplaced']] == [('Ram Thapa', 'potential')]
    assert _api(client, 'get', '/talent/nine-box', tw['emp']).status_code == 403


def test_hiring_analytics(client, tw):
    HiringOffer.objects.filter(pk=tw['offer'].pk).update(status='accepted')
    HiringApplication.objects.filter(pk=tw['app'].pk).update(status='hired', closed_at=timezone.now())
    d = _api(client, 'get', '/talent/hiring-analytics', tw['hr']).json()
    assert d['summary']['applications'] == 1 and d['summary']['hires'] == 1 and d['summary']['offerAcceptance'] == 100.0
    assert d['sources'][0]['source'] == 'referral' and d['sources'][0]['conversion'] == 100.0
    assert [f['stage'] for f in d['funnel']] == ['Applied', 'Interview', 'Offer']
    assert d['summary']['medianDaysToFill'] is not None
