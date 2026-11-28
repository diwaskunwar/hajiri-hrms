"""
The job description library: one versioned description per designation.

  draft      edited freely; at most one per designation.
  published  the version in force (one per designation). Publishing a draft retires the one before. A published
             version is never edited: "new version" copies it into a draft.
  retired    kept, with its acknowledgements.

Employees whose designation has a published version that asks for acknowledgement confirm they read it, with their
password (checked by the API under the reauth limiter) and their typed name. A hiring job can be made from a published
version: title, summary, responsibilities and requirements, and the grade's pay band as the salary range.
"""
from __future__ import annotations

from django.db import IntegrityError, transaction
from django.db.models import Count, F, Max, OuterRef, Q
from django.db.models.functions import Now

from hajiri.core.audit import audit
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.db.models import Designation, Employee, HiringJob, JdAcknowledgement, JobDescription

FIELDS = ('id', 'designation_id', 'version', 'title', 'summary', 'responsibilities', 'requirements', 'kpis', 'status',
          'requires_ack', 'published_at', 'created_at', 'updated_at')


def _row(r: dict) -> dict:
    return {'id': str(r['id']), 'designationId': str(r['designation_id']), 'designation': r.get('designation_name'),
            'version': r['version'], 'title': r['title'], 'summary': r['summary'], 'responsibilities': r['responsibilities'],
            'requirements': r['requirements'], 'kpis': r['kpis'], 'status': r['status'], 'requiresAck': r['requires_ack'],
            'publishedAt': r['published_at'].isoformat() if r['published_at'] else None,
            'updatedAt': r['updated_at'].isoformat() if r.get('updated_at') else None,
            **({'holders': r['holders'], 'acknowledged': r['acked']} if 'holders' in r else {})}


def library(company_id: str) -> list[dict]:
    """Every version, newest first per designation, with how many current holders acknowledged a published one."""
    holders = Employee.objects.for_company(company_id).filter(designation_ref_id=OuterRef('designation_id'),
                                                             status=Employee.Status.ACTIVE)
    rows = (JobDescription.objects.for_company(company_id)
            .annotate(designation_name=F('designation__name_en'),
                      holders=Count('designation__employees', filter=Q(designation__employees__status=Employee.Status.ACTIVE),
                                    distinct=True),
                      acked=Count('acknowledgements', filter=Q(acknowledgements__employee__in=holders.values('pk')), distinct=True))
            .order_by('designation__name_en', '-version').values(*FIELDS, 'designation_name', 'holders', 'acked'))
    return [_row(r) for r in rows]


def get(company_id: str, jd_id: str) -> dict:
    r = (JobDescription.objects.for_company(company_id).filter(pk=jd_id)
         .annotate(designation_name=F('designation__name_en')).values(*FIELDS, 'designation_name').first())
    if not r:
        raise NotFoundError('job description not found')
    out = _row(r)
    acks = (JdAcknowledgement.objects.for_company(company_id).filter(jd_id=jd_id).order_by('acknowledged_at')
            .values('employee_id', 'typed_name', 'acknowledged_at', emp_code=F('employee__emp_code'), name=F('employee__name_en')))
    acked = {str(a['employee_id']) for a in acks}
    out['acknowledgements'] = [{'employeeId': str(a['employee_id']), 'empCode': a['emp_code'], 'name': a['name'],
                                'typedName': a['typed_name'], 'at': a['acknowledged_at'].isoformat()} for a in acks]
    if r['status'] == JobDescription.Status.PUBLISHED:
        out['pending'] = [{'employeeId': str(e['id']), 'empCode': e['emp_code'], 'name': e['name_en']}
                          for e in Employee.objects.for_company(company_id)
                          .filter(designation_ref_id=r['designation_id'], status=Employee.Status.ACTIVE)
                          .order_by('emp_code').values('id', 'emp_code', 'name_en') if str(e['id']) not in acked]
    return out


def _clean(b: dict) -> dict:
    def items(key):
        return [str(x).strip() for x in b.get(key) or [] if str(x).strip()]
    kpis = [{'title': k['title'].strip(), 'target': (k.get('target') or '').strip() or None}
            for k in b.get('kpis') or [] if k.get('title', '').strip()]
    return {'title': b['title'], 'summary': b.get('summary') or '', 'responsibilities': items('responsibilities'),
            'requirements': items('requirements'), 'kpis': kpis, 'requires_ack': b.get('requiresAck', True)}


def create_draft(company_id: str, b: dict, actor_id: str) -> dict:
    """A new draft for a designation: from `fromId` (a version to copy) or from the body."""
    designation_id = b['designationId']
    if not Designation.objects.for_company(company_id).filter(pk=designation_id).exists():
        raise NotFoundError('designation not found')
    fields = _clean(b)
    with transaction.atomic():
        top = JobDescription.objects.for_company(company_id).filter(designation_id=designation_id).aggregate(v=Max('version'))['v']
        try:
            with transaction.atomic():
                row = JobDescription.objects.create(company_id=company_id, designation_id=designation_id, version=(top or 0) + 1,
                                                    created_by_id=actor_id, **fields)
        except IntegrityError as e:
            raise ConflictError('this designation already has a draft job description; edit that one') from e
        audit('create', 'job_description', actor_id=actor_id, row_id=str(row.pk),
              after={'designationId': designation_id, 'version': row.version, 'title': fields['title']})
    return get(company_id, str(row.pk))


def new_version(company_id: str, jd_id: str, actor_id: str) -> dict:
    src = JobDescription.objects.for_company(company_id).filter(pk=jd_id).first()
    if not src:
        raise NotFoundError('job description not found')
    return create_draft(company_id, {'designationId': str(src.designation_id), 'title': src.title, 'summary': src.summary,
                                     'responsibilities': src.responsibilities, 'requirements': src.requirements,
                                     'kpis': src.kpis, 'requiresAck': src.requires_ack}, actor_id)


def update_draft(company_id: str, jd_id: str, b: dict, actor_id: str) -> dict:
    with transaction.atomic():
        row = JobDescription.objects.for_company(company_id).select_for_update().filter(pk=jd_id).first()
        if not row:
            raise NotFoundError('job description not found')
        if row.status != JobDescription.Status.DRAFT:
            raise ConflictError('a published job description is not edited; make a new version from it')
        JobDescription.objects.for_company(company_id).filter(pk=jd_id).update(**_clean(b), updated_at=Now())
        audit('update', 'job_description', actor_id=actor_id, row_id=jd_id, after={'title': b['title']})
    return get(company_id, jd_id)


def delete_draft(company_id: str, jd_id: str, actor_id: str) -> None:
    with transaction.atomic():
        n, _ = JobDescription.objects.for_company(company_id).filter(pk=jd_id, status=JobDescription.Status.DRAFT).delete()
        if not n:
            raise ConflictError('only a draft can be deleted')
        audit('delete', 'job_description', actor_id=actor_id, row_id=jd_id)


def publish(company_id: str, jd_id: str, actor_id: str) -> dict:
    with transaction.atomic():
        row = JobDescription.objects.for_company(company_id).select_for_update().filter(pk=jd_id).first()
        if not row:
            raise NotFoundError('job description not found')
        if row.status != JobDescription.Status.DRAFT:
            raise ConflictError('only a draft can be published')
        if not row.responsibilities:
            raise BadRequestError('add at least one responsibility before publishing')
        retired = list(JobDescription.objects.for_company(company_id)
                       .filter(designation_id=row.designation_id, status=JobDescription.Status.PUBLISHED).values_list('pk', flat=True))
        JobDescription.objects.for_company(company_id).filter(pk__in=retired).update(status=JobDescription.Status.RETIRED,
                                                                                   updated_at=Now())
        JobDescription.objects.for_company(company_id).filter(pk=jd_id).update(
            status=JobDescription.Status.PUBLISHED, published_at=Now(), published_by_id=actor_id, updated_at=Now())
        audit('publish', 'job_description', actor_id=actor_id, row_id=jd_id,
              after={'version': row.version, 'retired': [str(i) for i in retired]})
    return get(company_id, jd_id)


def retire(company_id: str, jd_id: str, actor_id: str) -> dict:
    with transaction.atomic():
        n = (JobDescription.objects.for_company(company_id).filter(pk=jd_id, status=JobDescription.Status.PUBLISHED)
             .update(status=JobDescription.Status.RETIRED, updated_at=Now()))
        if not n:
            raise ConflictError('only the published version can be retired')
        audit('retire', 'job_description', actor_id=actor_id, row_id=jd_id)
    return get(company_id, jd_id)


# ---------------------------------------------------------------- the employee's own

def _published_for(company_id: str, employee_id: str) -> dict | None:
    designation_id = (Employee.objects.for_company(company_id).filter(pk=employee_id)
                      .values_list('designation_ref_id', flat=True).first())
    if not designation_id:
        return None
    return (JobDescription.objects.for_company(company_id)
            .filter(designation_id=designation_id, status=JobDescription.Status.PUBLISHED)
            .annotate(designation_name=F('designation__name_en')).values(*FIELDS, 'designation_name').first())


def mine(company_id: str, employee_id: str | None) -> dict:
    if not employee_id:
        return {'jd': None}
    r = _published_for(company_id, employee_id)
    if not r:
        return {'jd': None}
    ack = (JdAcknowledgement.objects.for_company(company_id).filter(jd_id=r['id'], employee_id=employee_id)
           .values('acknowledged_at', 'typed_name').first())
    return {'jd': _row(r), 'acknowledgedAt': ack['acknowledged_at'].isoformat() if ack else None,
            'typedName': ack['typed_name'] if ack else None}


def acknowledge(company_id: str, user_id: str, employee_id: str | None, jd_id: str, typed_name: str) -> dict:
    """The password was already checked by the API."""
    if not employee_id:
        raise ForbiddenError('only an employee can acknowledge a job description')
    r = _published_for(company_id, employee_id)
    if not r or str(r['id']) != str(jd_id):
        raise ConflictError('this is not the job description in force for your designation')
    with transaction.atomic():
        try:
            with transaction.atomic():
                JdAcknowledgement.objects.create(jd_id=jd_id, employee_id=employee_id, typed_name=typed_name.strip(),
                                                 user_id=user_id)
        except IntegrityError as e:
            raise ConflictError('you already acknowledged this job description') from e
        audit('acknowledge', 'job_description', actor_id=user_id, row_id=str(jd_id), after={'employeeId': str(employee_id)})
    return mine(company_id, employee_id)


def pending_ack_count(company_id: str, employee_id: str | None) -> int:
    """1 when the employee's job description in force asks for acknowledgement they have not given (the action inbox)."""
    if not employee_id:
        return 0
    r = _published_for(company_id, employee_id)
    if not r or not r['requires_ack']:
        return 0
    return 0 if JdAcknowledgement.objects.for_company(company_id).filter(jd_id=r['id'], employee_id=employee_id).exists() else 1


# ---------------------------------------------------------------- hiring

def make_job_posting(user, jd_id: str) -> dict:
    """A draft hiring job from a published version (through the hiring module's own create, so its checks apply)."""
    from hajiri.core.auth import company_id_of
    from hajiri.hiring.services import create_job
    company_id = company_id_of(user)
    jd = (JobDescription.objects.for_company(company_id).filter(pk=jd_id)
          .values('id', 'title', 'summary', 'responsibilities', 'requirements', 'status', 'designation__org_unit_id',
                  pay_min=F('designation__grade_ref__pay_min'), pay_max=F('designation__grade_ref__pay_max')).first())
    if not jd:
        raise NotFoundError('job description not found')
    if jd['status'] != JobDescription.Status.PUBLISHED:
        raise ConflictError('make a job posting from the published version')
    desc = '\n'.join([jd['summary'], '', 'Responsibilities:', *[f'- {x}' for x in jd['responsibilities']]]).strip()
    body = {'title': jd['title'][:120], 'description': desc, 'requirements': '\n'.join(f'- {x}' for x in jd['requirements']),
            **({'orgUnitId': str(jd['designation__org_unit_id'])} if jd['designation__org_unit_id'] else {}),
            **({'salaryMin': f"{jd['pay_min']:.2f}", 'salaryMax': f"{jd['pay_max']:.2f}"} if jd['pay_min'] is not None else {})}
    job_id = create_job(user, body)
    HiringJob.objects.for_company(company_id).filter(pk=job_id).update(jd_id=jd_id)
    return {'jobId': job_id}


__all__ = ['library', 'get', 'create_draft', 'new_version', 'update_draft', 'delete_draft', 'publish', 'retire', 'mine',
           'acknowledge', 'pending_ack_count', 'make_job_posting']
