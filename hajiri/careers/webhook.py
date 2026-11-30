"""
Careers webhooks for a company website (for example a Next.js site), called from the website's server with the
company's key (never from the browser, which would show the key to anyone):

1. Jobs feed: GET /api/v1/public/careers/webhook/jobs
   The open jobs HR published in Hajiri, for the website to show: the key's company and, when it is in a group, every
   company of the group (each job names its company). Jobs the website posts itself are not in it.

2. Applications: POST /api/v1/public/careers/webhook
   Authorization: Bearer hjw_...
   {"job": {"id": "<id from the jobs feed>"}            # a job published in Hajiri
     or {"ref": "fabrication-supervisor", "title": "Fabrication Supervisor", "location": "Birgunj",
         "department": "Engineering", "company": "HINFRA"},  # a job the website posts itself (made the first time;
                                                            # company: a group company's code, else the key's)
    "name": "...", "email": "...", "phone": "...", "coverNote": "...", "experienceYears": 4,
    "currentEmployer": "...", "answers": {"<question id>": "..."},
    "cvFilename": "cv.pdf", "cvDataUrl": "data:application/pdf;base64,...", "consent": true}
   HR sees it in Hiring with the rest. 201 {ok, applicationId, jobId, job: {id, title, ref, company: {code, name}}}
   (the job and company in the same shape as the jobs feed, so both sides match); 200 with duplicate: true when that
   person already applied for that job.

The key belongs to one company and is made under Hiring → Settings; only its SHA-256 is kept, so it is shown once.
Calls that carry an Origin or Referer (a browser) must come from a listed website.
"""
from __future__ import annotations

import hashlib
import re
import secrets
import uuid

from django.db import IntegrityError, transaction
from django.db.models import F
from django.db.models.functions import Now
from django.utils import timezone
from rest_framework import serializers

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, company_id_of
from hajiri.core.errors import BadRequestError, ForbiddenError, NotFoundError, UnauthorizedError
from hajiri.core.settings_store import get_setting, put_setting
from hajiri.core.validation import plain, validate
from hajiri.db.models import Company, CompanySetting, HiringApplication, HiringJob
from hajiri.features.service import feature_on
from hajiri.files.pdf_scan import pdf_problem
from hajiri.files.store import parse_upload, save_file
from hajiri.hiring.serializers import (PHONE, AnswerField, ConsentField, RecordField, StrictSerializer, number_or_null,
                                      opt_text, text)
from hajiri.hiring.services import (_need_module, add_event, clean_answers, company_name, email_candidate, job_watchers,
                                    score_application, upsert_candidate)
from hajiri.notifications.service import notify

KEY = 'hiring.webhook'
PREFIX = 'hjw_'
REF = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}$')
#: Websites allowed to send (checked when the call carries an Origin or Referer). `*` stands for any part of a host
#: name (Vercel preview addresses change with every deploy). HR edits the list under Hiring → Settings.
DEFAULT_ORIGINS = ['http://localhost:*', 'http://127.0.0.1:*']
ORIGIN = re.compile(r'^https?://[A-Za-z0-9*.-]+(:(\d{1,5}|\*))?$')


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------- the key (HR)

def _origins(v: dict | None) -> list[str]:
    o = (v or {}).get('origins')
    return o if isinstance(o, list) else list(DEFAULT_ORIGINS)


def _info(v: dict | None) -> dict:
    if not v or not v.get('sha256'):
        return {'on': False, 'origins': _origins(v)}
    return {'on': True, 'hint': v.get('hint'), 'createdAt': v.get('createdAt'), 'lastUsedAt': v.get('lastUsedAt'),
            'received': v.get('received', 0), 'origins': _origins(v)}


def webhook_info(user: AuthUser) -> dict:
    _need_module(user)
    return _info(get_setting(company_id_of(user), KEY))


def new_key(user: AuthUser) -> dict:
    """A new key (the old one stops working). The key itself is returned this once; only its hash is kept."""
    _need_module(user)
    company_id = company_id_of(user)
    token = PREFIX + secrets.token_urlsafe(32)
    v = {'sha256': _sha(token), 'hint': token[-4:], 'createdAt': timezone.now().isoformat(), 'received': 0,
         'origins': _origins(get_setting(company_id, KEY))}
    with transaction.atomic():
        put_setting(company_id, KEY, v, updated_by=user.id)
        audit('update', 'company_setting', actor_id=user.id, row_id=None, after={'key': KEY, 'action': 'new key'})
    return {**_info(v), 'key': token}


def remove_key(user: AuthUser) -> dict:
    _need_module(user)
    company_id = company_id_of(user)
    keep = {'origins': _origins(get_setting(company_id, KEY))}
    with transaction.atomic():
        put_setting(company_id, KEY, keep, updated_by=user.id)
        audit('update', 'company_setting', actor_id=user.id, row_id=None, after={'key': KEY, 'action': 'removed'})
    return _info(keep)


class OriginsIn(serializers.Serializer):
    origins = serializers.ListField(child=serializers.RegexField(
        ORIGIN, error_messages={'invalid': 'a web address like https://example.com (no path)'}), max_length=20)


def set_origins(user: AuthUser, body: dict) -> dict:
    """The websites allowed to send applications."""
    _need_module(user)
    company_id = company_id_of(user)
    origins = [o.rstrip('/').lower() for o in plain(validate(OriginsIn, body))['origins']]
    v = {**(get_setting(company_id, KEY) or {}), 'origins': origins}
    with transaction.atomic():
        put_setting(company_id, KEY, v, updated_by=user.id)
        audit('update', 'company_setting', actor_id=user.id, row_id=None, after={'key': KEY, 'origins': origins})
    return _info(v)


def _origin_allowed(origin: str, allowed: list[str]) -> bool:
    for a in allowed:
        pattern = '^' + re.escape(a.lower()).replace(r'\*', '[a-z0-9-]+') + '$'
        if re.match(pattern, origin.lower()):
            return True
    return False


def origin_of(origin: str | None, referer: str | None) -> str | None:
    """The site a browser call came from (Origin, else the Referer's scheme and host); None from a server."""
    if origin and origin != 'null':
        return origin.rstrip('/')
    m = re.match(r'^(https?://[^/]+)', referer or '')
    return m[1] if m else None


# ---------------------------------------------------------------- receiving

class JobRefIn(StrictSerializer):
    """A job from the jobs feed (`id`), or one the website posts itself (`ref` and `title`)."""
    id = serializers.UUIDField(required=False)
    ref = serializers.RegexField(REF, required=False,
                                 error_messages={'invalid': 'letters, digits and . _ : / - only (up to 120)'})
    title = text(160, min_length=2, required=False)
    location = opt_text(120)
    department = opt_text(60)
    #: For a job the website posts itself: the code of the group company it is for (HINFRA...), from the jobs feed's
    #: `company.code`. Without it, the job belongs to the company of the key.
    company = serializers.CharField(max_length=32, required=False, allow_blank=True)

    def validate(self, attrs):
        if not attrs.get('id') and not (attrs.get('ref') and attrs.get('title')):
            raise serializers.ValidationError('give the job id (from the jobs feed), or the website ref and title')
        return attrs


class WebhookIn(StrictSerializer):
    job = JobRefIn()
    name = text(120, min_length=2)
    email = serializers.EmailField(max_length=200)
    phone = serializers.RegexField(PHONE, required=False, allow_null=True, allow_blank=True,
                                   error_messages={'invalid': 'enter a valid phone number'})
    experienceYears = number_or_null(min_value=0, max_value=60)
    currentEmployer = opt_text(120)
    coverNote = opt_text(4000)
    cvFilename = text(200, min_length=1, required=False)
    cvDataUrl = serializers.CharField(min_length=20, max_length=6_000_000, trim_whitespace=False, required=False)
    answers = RecordField(child=AnswerField(), key_max=20, required=False)
    consent = ConsentField()


def company_for_key(header: str | None) -> str:
    """The company whose webhook key is in the Authorization header."""
    token = (header or '').removeprefix('Bearer ').strip()
    if not token.startswith(PREFIX) or len(token) > 100:
        raise UnauthorizedError('a valid webhook key is required (Authorization: Bearer hjw_...)')
    # Across companies on purpose: the key is what names the company (only its SHA-256 is stored), as a session token
    # names its account.
    row = (CompanySetting.objects.filter(key=KEY, value__sha256=_sha(token))
           .values_list('company_id', flat=True).first())
    if not row:
        raise UnauthorizedError('a valid webhook key is required (Authorization: Bearer hjw_...)')
    company_id = str(row)
    if not feature_on(company_id, 'hiring'):
        raise ForbiddenError('hiring is switched off for this company')
    return company_id


def _job_for(company_id: str, j: dict) -> dict:
    """The Hajiri job for the website's job, made (open, posted by the website) the first time."""
    fields = ('id', 'title', 'questions', 'stages', 'experience_min', 'experience_max', 'hiring_manager_id', 'status')
    qs = HiringJob.objects.for_company(company_id).filter(external_ref=j['ref'])
    job = qs.values(*fields).first()
    if not job:
        try:
            with transaction.atomic():
                HiringJob.objects.create(
                    company_id=company_id, external_ref=j['ref'], title=j['title'], location=j.get('location') or None,
                    category=j.get('department') or None, status=HiringJob.Status.OPEN, published_at=Now(),
                    description='Posted on the company website. Applications arrive through the careers webhook.')
        except IntegrityError:   # a parallel application made it first
            pass
        job = qs.values(*fields).first()
    job['id'] = str(job['id'])
    job['questions'] = job['questions'] or []
    job['stages'] = job['stages'] or ['Applied']
    return job


def _company_card(company_id: str) -> dict:
    co = Company.objects.for_company(company_id).values('code', 'name_en').get()
    return {'code': co['code'], 'name': co['name_en']}


def _company_by_code(key_company: str, code: str) -> str:
    """A group company of the key's company, by its code (any case)."""
    ids = _sister_companies(key_company)
    found = Company.objects.filter(pk__in=ids, code__iexact=code).values_list('id', flat=True).first()
    if not found:
        raise BadRequestError(f'{code} is not a company this key can send to (use company.code from the jobs feed)')
    return str(found)


def _check_origin(company_id: str, origin: str | None) -> None:
    if origin and not _origin_allowed(origin, _origins(get_setting(company_id, KEY))):
        raise ForbiddenError(f'{origin} is not allowed; add it under Hiring → Settings')


def _sister_companies(company_id: str) -> list[str]:
    """The key's company and, when it is in a group, every company of the group (a group website shows them all)."""
    group = Company.objects.for_company(company_id).values_list('group_id', flat=True).first()
    ids = Company.objects.in_group(group).values_list('id', flat=True) if group else [company_id]
    from .services import _careers_on
    return [str(i) for i in ids if _careers_on(str(i))]


def jobs_feed(header: str | None, origin: str | None = None) -> dict:
    """The open jobs HR published in Hajiri, for the website to show: the key's company and its group's companies.
    Each job says which company it is for; applications for it are sent with {"job": {"id": ...}}."""
    from .services import _public_values, open_jobs, public_questions
    company_id = company_for_key(header)
    _check_origin(company_id, origin)
    companies = {str(c['id']): c for c in Company.objects.filter(pk__in=_sister_companies(company_id))
                 .values('id', 'code', 'name_en')}
    jobs = []
    for cid, co in companies.items():
        qs = open_jobs(cid).order_by(F('published_at').desc(nulls_last=True))[:200]
        questions = {str(r['id']): r['questions'] or [] for r in qs.values('id', 'questions')}
        for j in _public_values(qs):
            jobs.append({**j, 'company': {'code': co['code'], 'name': co['name_en']},
                         'questions': public_questions(questions.get(j['id'], []))})
    jobs.sort(key=lambda j: str(j.get('published_at') or ''), reverse=True)
    return {'jobs': jobs, 'count': len(jobs)}


def _feed_job(company_id: str, job_id) -> dict:
    """An open Hajiri job by id, in the key's company or its group."""
    from .services import open_jobs
    for cid in _sister_companies(company_id):
        j = (open_jobs(cid).filter(pk=job_id).values('id', 'company_id', 'title', 'questions', 'stages', 'experience_min',
                                                     'experience_max', 'hiring_manager_id').first())
        if j:
            return {**j, 'id': str(j['id']), 'company_id': str(j['company_id']), 'questions': j['questions'] or [],
                    'stages': j['stages'] or ['Applied']}
    raise NotFoundError('This job is no longer accepting applications.')


def receive(header: str | None, body: dict, origin: str | None = None) -> dict:
    company_id = company_for_key(header)
    _check_origin(company_id, origin)
    b = plain(validate(WebhookIn, body))
    if bool(b.get('cvDataUrl')) != bool(b.get('cvFilename')):
        raise BadRequestError('send cvFilename and cvDataUrl together')
    cv = None
    if b.get('cvDataUrl'):
        cv = parse_upload(b['cvDataUrl'], allowed=('application/pdf',))
        problem = pdf_problem(cv.data)
        if problem:
            raise BadRequestError(problem)
    key_company = company_id
    feed_job = _feed_job(company_id, b['job']['id']) if b['job'].get('id') else None
    if feed_job:
        company_id = feed_job['company_id']   # a sister company's job: the application belongs to that company
    elif b['job'].get('company'):
        company_id = _company_by_code(key_company, b['job']['company'])
    answers = clean_answers(feed_job['questions'], b.get('answers')) if feed_job else {}
    with transaction.atomic():
        job = feed_job or _job_for(company_id, b['job'])
        cand = upsert_candidate(company_id, b['name'], b['email'], b.get('phone') or None)
        existing = (HiringApplication.objects.for_company(company_id).filter(job_id=job['id'], candidate_id=cand)
                    .values_list('id', flat=True).first())
        if existing:
            return _answer(company_id, job, str(existing), duplicate=True)
        app_id = str(uuid.uuid4())
        cv_id = None
        if cv:
            name = re.sub(r'[^\w.\- ]', '_', b['cvFilename'])[:120] or 'cv.pdf'
            cv_id = save_file(company_id=company_id, purpose='hiring_cv', filename=name, file=cv, uploaded_by=None,
                              attached_to=f'hiring_application:{app_id}')['id']
        score = score_application(job, b.get('experienceYears'), answers)
        HiringApplication.objects.create(
            id=app_id, company_id=company_id, job_id=job['id'], candidate_id=cand, stage=job['stages'][0],
            source=HiringApplication.Source.CAREERS, cv_file_id=cv_id, cover_note=b.get('coverNote'), answers=answers,
            experience_years=None if b.get('experienceYears') is None else str(b['experienceYears']),
            current_employer=b.get('currentEmployer'), score=score['score'], score_detail=score['detail'],
            knocked_out=score['knockedOut'], consent_at=Now())
        add_event(company_id=company_id, application_id=app_id, actor_id=None, kind='applied',
                  body='Applied on the company website')
        company = company_name(company_id)
        email_candidate(
            company_id=company_id, application_id=app_id, to=b['email'].lower(), actor_id=None,
            template='hiring.received', title=f"We received your application for {job['title']}",
            body=(f"Thank you for applying for the {job['title']} role at {company}. Our team will review your "
                  f"application and contact you if your profile matches what we are looking for.\n\n"
                  f"If you did not apply, you can ignore this message.\n\n{company}"))
        for user_id in job_watchers(company_id, job['hiring_manager_id'] and str(job['hiring_manager_id'])):
            notify(company_id=company_id, user_id=user_id, template='hiring.applied',
                   title=f"New application: {job['title']}", body=f"{b['name']} applied on the website.",
                   payload={'applicationId': app_id, 'jobId': job['id']})
        v = get_setting(key_company, KEY) or {}
        put_setting(key_company, KEY, {**v, 'lastUsedAt': timezone.now().isoformat(),
                                      'received': int(v.get('received') or 0) + 1})
    return _answer(company_id, job, app_id, duplicate=False)


def _answer(company_id: str, job: dict, application_id: str, *, duplicate: bool) -> dict:
    """What was stored, so the website can match it to its own records: the application, and the job with its
    company (the same shape as the jobs feed)."""
    ref = HiringJob.objects.for_company(company_id).filter(pk=job['id']).values_list('external_ref', flat=True).first()
    return {'ok': True, 'duplicate': duplicate, 'applicationId': application_id, 'jobId': job['id'],
            'job': {'id': job['id'], 'title': job['title'], 'ref': ref, 'company': _company_card(company_id)}}
