"""
The company's activity log, in plain words: "Sita Sharma changed a salary · 2 hours ago".

It reads the tamper-evident audit log (hajiri.core.audit). That log is shared by every company, so this view shows the
actions of people who work in this company. Someone who also works in a sister company has only their actions on this
company's employee records shown here. Values are never shown (the audit log keeps which fields changed, not personal
data); each row links to the record where one exists.

HR and administrators only.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

from django.db.models import Q

from hajiri.core.auth import AuthUser, company_id_of, has_role
from hajiri.core.clock import NPT
from hajiri.core.errors import BadRequestError, ForbiddenError
from hajiri.core.users import company_users
from hajiri.db.models import AppUser, AuditLog, CompanyMembership, Employee

PAGE = 50

# What a record is, in everyday words.
THING = {
    'employee': 'an employee record', 'employee_assignment': 'a job placement', 'salary_assignment': 'a salary',
    'payroll_run': 'a pay run', 'payslip': 'a payslip', 'leave_request': 'a leave request', 'leave_type': 'a leave type',
    'leave_ledger': 'a leave balance', 'attendance_day': 'an attendance day', 'attendance_change_request': 'an attendance correction',
    'regularisation_request': 'an attendance request', 'ot_slip': 'overtime', 'shift': 'a shift', 'holiday': 'a holiday',
    'app_user': 'a user account', 'company_setting': 'a company setting', 'company_policy': 'a company policy',
    'designation': 'a designation', 'org_unit': 'a department', 'branch': 'a branch', 'profile_change_request': 'a profile change',
    'employee_document': 'an employee document', 'loan': 'a loan', 'tax_declaration': 'a tax declaration',
    'hiring_job': 'a job opening', 'hiring_offer': 'a job offer', 'hiring_requisition': 'a hiring request',
    'hiring_application': 'a job application', 'preboarding_invite': 'a pre-boarding link', 'lifecycle_case': 'an onboarding or exit checklist',
    'lifecycle_task': 'a checklist task', 'lifecycle_template': 'a checklist template', 'perf_review': 'a performance review',
    'perf_cycle': 'a review cycle', 'perf_goal': 'a goal', 'task': 'a task', 'task_board': 'a task board', 'task_template': 'a ready-made task',
    'signature_request': 'a document for signing', 'journal_entry': 'an accounting voucher', 'bank_file': 'a bank salary file',
    'statutory_deposit': 'a tax or fund deposit', 'gl_account': 'an account', 'job_grade': 'a grade', 'job_family': 'a job family',
    'job_description': 'a job description', 'merit_cycle': 'an increment round', 'merit_proposal': 'an increment',
    'expense_claim': 'an expense claim', 'asset': 'an asset', 'device': 'an attendance device', 'workflow_instance': 'an approval',
    'report_schedule': 'a scheduled report', 'contractor_payment': 'a contractor payment', 'cost_centre': 'a cost centre',
}
DONE = {
    'create': 'added', 'update': 'changed', 'delete': 'removed', 'approve': 'approved', 'reject': 'rejected',
    'cancel': 'cancelled', 'submit': 'submitted', 'publish': 'published', 'lock': 'locked', 'reopen': 'reopened',
    'void': 'voided', 'archive': 'archived', 'apply': 'applied', 'sign': 'signed', 'decline': 'declined', 'send': 'sent',
    'revoke': 'revoked', 'accepted': 'accepted', 'declined': 'declined', 'hire': 'hired', 'retire': 'retired',
    'acknowledge': 'acknowledged', 'upload': 'uploaded', 'confirm': 'confirmed', 'start': 'started', 'build': 'prepared',
    'withdraw': 'withdrew', 'login': 'signed in to', 'compute': 'calculated', 'review': 'reviewed',
}
AREAS = {
    'people': ('employee', 'employee_assignment', 'designation', 'org_unit', 'branch', 'profile_change_request', 'employee_document',
               'app_user', 'lifecycle_case', 'lifecycle_task', 'lifecycle_template', 'job_grade', 'job_family', 'job_description'),
    'pay': ('salary_assignment', 'payroll_run', 'payslip', 'loan', 'tax_declaration', 'journal_entry', 'bank_file', 'statutory_deposit',
            'gl_account', 'merit_cycle', 'merit_proposal', 'contractor_payment', 'cost_centre'),
    'time': ('leave_request', 'leave_type', 'leave_ledger', 'attendance_day', 'attendance_change_request', 'regularisation_request',
             'ot_slip', 'shift', 'holiday', 'device'),
    'hiring': ('hiring_job', 'hiring_offer', 'hiring_requisition', 'hiring_application', 'preboarding_invite'),
    'settings': ('company_setting', 'company_policy', 'report_schedule'),
}
AREA_LABEL = {'people': 'People', 'pay': 'Pay & finance', 'time': 'Time & leave', 'hiring': 'Hiring', 'settings': 'Settings'}


def describe(action: str, table: str) -> str:
    verb = DONE.get(action) or action.replace('_', ' ')
    thing = THING.get(table) or ('a ' + table.replace('_', ' '))
    return f'{verb} {thing}'


def _day_start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=NPT)


def activity_log(user: AuthUser, q: dict) -> dict:
    if not has_role(user, 'hr'):
        raise ForbiddenError('The activity log is for HR and administrators.')
    cid = company_id_of(user)
    people = {str(u['id']): u['name'] for u in company_users(cid, active_only=False)}
    # People who also work in another company: only their actions on this company's employee records. These two reads
    # are account lookups across companies on purpose (tenancy allow-list).
    elsewhere = set(str(u) for u in CompanyMembership.objects.filter(user_id__in=list(people)).exclude(company_id=cid)
                    .values_list('user_id', flat=True))
    elsewhere |= set(str(u) for u in AppUser.objects.filter(pk__in=list(people), company_id__isnull=False).exclude(company_id=cid)
                     .values_list('id', flat=True))
    only_here = [u for u in people if u not in elsewhere]
    emp_ids = [str(e) for e in Employee.objects.for_company(cid).values_list('id', flat=True)]
    scope = Q(actor_id__in=only_here) | (Q(actor_id__in=list(elsewhere)) & Q(row_id__in=emp_ids))
    qs = AuditLog.objects.filter(scope)
    if q.get('person'):
        if q['person'] not in people:
            raise BadRequestError('unknown person')
        qs = qs.filter(actor_id=q['person'])
    if q.get('area'):
        if q['area'] not in AREAS:
            raise BadRequestError('unknown area')
        qs = qs.filter(table_name__in=AREAS[q['area']])
    try:
        if q.get('from'):
            qs = qs.filter(occurred_at__gte=_day_start(date.fromisoformat(q['from'])))
        if q.get('to'):
            qs = qs.filter(occurred_at__lt=_day_start(date.fromisoformat(q['to']) + timedelta(days=1)))
        if q.get('before'):
            qs = qs.filter(id__lt=int(q['before']))
    except ValueError as e:
        raise BadRequestError('dates are YYYY-MM-DD') from e
    if q.get('employee'):
        qs = qs.filter(row_id=q['employee'])
    rows = list(qs.order_by('-id').values('id', 'occurred_at', 'actor_id', 'action', 'table_name', 'row_id')[:PAGE + 1])
    more = len(rows) > PAGE
    rows = rows[:PAGE]
    names = dict(Employee.objects.for_company(cid).filter(pk__in=[r['row_id'] for r in rows if r['table_name'] == 'employee'
                                                                  and r['row_id']]).values_list('id', 'name_en'))
    names = {str(k): v for k, v in names.items()}
    out = []
    for r in rows:
        who = people.get(str(r['actor_id']), 'Someone')
        what = describe(r['action'], r['table_name'])
        about = names.get(r['row_id'] or '')
        out.append({'id': r['id'], 'at': r['occurred_at'].isoformat(), 'who': who, 'personId': str(r['actor_id']),
                    'text': f"{who} {what}" + (f" ({about})" if about else ''),
                    'area': next((a for a, ts in AREAS.items() if r['table_name'] in ts), None),
                    'link': f"/employees/{r['row_id']}" if r['table_name'] == 'employee' and about else None})
    return {'items': out, 'more': more, 'next': out[-1]['id'] if more and out else None,
            'people': [{'value': k, 'label': v} for k, v in sorted(people.items(), key=lambda x: x[1])],
            'areas': [{'value': k, 'label': v} for k, v in AREA_LABEL.items()]}
