"""Careers webhook: a company website sends the applications it receives (receive-only, with the company's key)."""
from __future__ import annotations

import base64
import json

from django.test import Client

from hajiri.db.models import HiringApplication, HiringJob
from tests.core.fixtures import bearer

URL = '/api/v1/public/careers/webhook'
PDF = 'data:application/pdf;base64,' + base64.b64encode(b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF').decode()


def _call(method, path, body=None, **headers):
    c = Client()
    r = getattr(c, method)(path, json.dumps(body) if body is not None else None, content_type='application/json',
                           **headers)
    return r.status_code, (r.json() if r.content else {})


def _app(**over):
    return {'job': {'ref': 'fabrication-supervisor', 'title': 'Fabrication Supervisor', 'location': 'Birgunj',
                    'department': 'Engineering'},
            'name': 'Asha Rai', 'email': 'Asha@Example.com', 'phone': '+977 9800000000', 'experienceYears': 4,
            'coverNote': 'I would like to join.', 'consent': True, **over}


def test_hr_makes_a_key_and_the_website_sends_applications(demo, login_as):
    hr = login_as(['hr'])
    code, out = _call('get', '/api/v1/hiring/webhook', **bearer(hr.token))
    assert code == 200 and out['webhook']['on'] is False and out['webhook']['origins']
    code, out = _call('post', '/api/v1/hiring/webhook', {}, **bearer(hr.token))
    assert code == 200 and out['webhook']['key'].startswith('hjw_')
    key = out['webhook']['key']
    _, again = _call('get', '/api/v1/hiring/webhook', **bearer(hr.token))
    assert again['webhook']['on'] and 'key' not in again['webhook'] and again['webhook']['hint'] == key[-4:]

    # No key, a wrong key: refused.
    assert _call('post', URL, _app())[0] == 401
    assert _call('post', URL, _app(), HTTP_AUTHORIZATION='Bearer hjw_wrong')[0] == 401

    code, out = _call('post', URL, _app(cvFilename='Asha CV.pdf', cvDataUrl=PDF), HTTP_AUTHORIZATION=f'Bearer {key}')
    assert code == 201, out
    job = HiringJob.objects.get(pk=out['jobId'])
    assert job.company_id == demo['company_id'] or str(job.company_id) == demo['company_id']
    assert job.external_ref == 'fabrication-supervisor' and job.status == 'open' and job.location == 'Birgunj'
    a = HiringApplication.objects.get(pk=out['applicationId'])
    assert a.cv_file_id and a.cover_note == 'I would like to join.' and a.consent_at

    # A second person for the same website job lands on the same Hajiri job; the same person again is a duplicate.
    code, two = _call('post', URL, _app(name='Bikash KC', email='bikash@example.com'), HTTP_AUTHORIZATION=f'Bearer {key}')
    assert code == 201 and two['jobId'] == out['jobId']
    code, dup = _call('post', URL, _app(email='asha@example.com'), HTTP_AUTHORIZATION=f'Bearer {key}')
    assert code == 200 and dup['duplicate'] and dup['applicationId'] == out['applicationId']
    assert HiringJob.objects.filter(external_ref='fabrication-supervisor').count() == 1

    # Website jobs are not listed on Hajiri's own careers page.
    _, listed = _call('get', '/api/v1/public/careers/jobs')
    assert all(j['id'] != out['jobId'] for j in listed.get('jobs', []))

    _, info = _call('get', '/api/v1/hiring/webhook', **bearer(hr.token))
    assert info['webhook']['received'] == 2

    # A new key replaces the old one; turning off stops it.
    _, new = _call('post', '/api/v1/hiring/webhook', {}, **bearer(hr.token))
    assert _call('post', URL, _app(email='c@example.com'), HTTP_AUTHORIZATION=f'Bearer {key}')[0] == 401
    _call('delete', '/api/v1/hiring/webhook', **bearer(hr.token))
    assert _call('post', URL, _app(email='d@example.com'), HTTP_AUTHORIZATION=f"Bearer {new['webhook']['key']}")[0] == 401


def test_bad_bodies_are_refused(demo, login_as):
    hr = login_as(['hr'])
    key = _call('post', '/api/v1/hiring/webhook', {}, **bearer(hr.token))[1]['webhook']['key']
    auth = {'HTTP_AUTHORIZATION': f'Bearer {key}'}
    assert _call('post', URL, _app(consent=False), **auth)[0] == 400
    assert _call('post', URL, _app(job={'ref': 'bad ref!', 'title': 'X role'}), **auth)[0] == 400
    assert _call('post', URL, _app(cvDataUrl=PDF), **auth)[0] == 400          # a CV without its file name
    assert _call('post', URL, _app(extra='x'), **auth)[0] == 400


def test_only_hiring_staff_manage_the_key(demo, login_as):
    emp = login_as(['employee'], employee_id=demo['sita'])
    assert _call('post', '/api/v1/hiring/webhook', {}, **bearer(emp.token))[0] in (403, 404)


def test_only_listed_websites_may_send(demo, login_as):
    hr = login_as(['hr'])
    w = _call('post', '/api/v1/hiring/webhook', {}, **bearer(hr.token))[1]['webhook']
    key = {'HTTP_AUTHORIZATION': f"Bearer {w['key']}"}
    assert w['origins'] == ['http://localhost:*', 'http://127.0.0.1:*']
    _call('put', '/api/v1/hiring/webhook', {'origins': ['https://group.example', 'https://www.group.example',
                                                        'https://site-*-team.vercel.app', 'http://localhost:*']},
          **bearer(hr.token))
    ok = [('HTTP_ORIGIN', 'https://group.example'), ('HTTP_ORIGIN', 'https://site-abc123-team.vercel.app'),
          ('HTTP_ORIGIN', 'http://localhost:3000'), ('HTTP_REFERER', 'https://www.group.example/careers/x')]
    for i, (h, v) in enumerate(ok):
        assert _call('post', URL, _app(email=f'ok{i}@example.com'), **key, **{h: v})[0] == 201, v
    for v in ('https://evil.example', 'https://group.example.evil.example', 'https://other-team.vercel.app'):
        assert _call('post', URL, _app(email='no@example.com'), **key, HTTP_ORIGIN=v)[0] == 403, v

    # HR edits the list; a bad address is refused.
    code, out = _call('put', '/api/v1/hiring/webhook', {'origins': ['https://careers.example.com']}, **bearer(hr.token))
    assert code == 200 and out['webhook']['origins'] == ['https://careers.example.com']
    assert _call('post', URL, _app(email='z@example.com'), **key, HTTP_ORIGIN='https://group.example')[0] == 403
    assert _call('put', '/api/v1/hiring/webhook', {'origins': ['https://x.com/path']}, **bearer(hr.token))[0] == 400


def test_jobs_feed_and_applying_to_a_feed_job(demo, login_as):
    from hajiri.db.models import HiringJob
    hr = login_as(['hr'])
    key = {'HTTP_AUTHORIZATION': f"Bearer {_call('post', '/api/v1/hiring/webhook', {}, **bearer(hr.token))[1]['webhook']['key']}"}
    job = HiringJob.objects.create(company_id=demo['company_id'], title='Site Engineer', status='open', location='Kathmandu',
                                   questions=[{'id': 'q1', 'kind': 'text', 'label': 'Why us?', 'required': True}])
    assert _call('get', URL + '/jobs')[0] == 401
    code, feed = _call('get', URL + '/jobs', **key)
    assert code == 200
    j = next(x for x in feed['jobs'] if x['id'] == str(job.id))
    assert j['title'] == 'Site Engineer' and j['company']['code'] and j['questions'][0]['label'] == 'Why us?'
    assert _call('get', URL + '/jobs', **key, HTTP_ORIGIN='https://evil.example')[0] == 403

    # Applying with the job id; required questions are checked.
    assert _call('post', URL, _app(job={'id': str(job.id)}), **key)[0] == 400
    code, out = _call('post', URL, _app(job={'id': str(job.id)}, answers={'q1': 'Good projects'}), **key)
    assert code == 201 and out['jobId'] == str(job.id)
    assert HiringApplication.objects.get(pk=out['applicationId']).answers == {'q1': 'Good projects'}

    # A job the website posted itself is not in the feed; a closed job takes no applications.
    _call('post', URL, _app(email='w@example.com'), **key)
    _, feed = _call('get', URL + '/jobs', **key)
    assert all(x['title'] != 'Fabrication Supervisor' for x in feed['jobs'])
    HiringJob.objects.filter(pk=job.id).update(status='closed')
    assert _call('post', URL, _app(job={'id': str(job.id)}, email='late@example.com', answers={'q1': 'x'}), **key)[0] == 404


def test_both_webhooks_name_the_company_and_job(demo, login_as):
    from hajiri.db.models import Company, HiringJob
    hr = login_as(['hr'])
    key = {'HTTP_AUTHORIZATION': f"Bearer {_call('post', '/api/v1/hiring/webhook', {}, **bearer(hr.token))[1]['webhook']['key']}"}
    code = Company.objects.get(pk=demo['company_id']).code
    job = HiringJob.objects.create(company_id=demo['company_id'], title='Accountant', status='open')
    feed = _call('get', URL + '/jobs', **key)[1]
    fj = next(x for x in feed['jobs'] if x['id'] == str(job.id))
    _, out = _call('post', URL, _app(job={'id': fj['id']}), **key)
    assert out['job'] == {'id': str(job.id), 'title': 'Accountant', 'ref': None, 'company': fj['company']}

    # A website job for a named group company; an unknown company is refused.
    _, own = _call('post', URL, _app(job={'ref': 'acct-2', 'title': 'Accountant II', 'company': code.lower()},
                                     email='e@example.com'), **key)
    assert own['job']['ref'] == 'acct-2' and own['job']['company']['code'] == code
    assert _call('post', URL, _app(job={'ref': 'x-1', 'title': 'X role', 'company': 'NOPE'}, email='f@example.com'),
                 **key)[0] == 400
