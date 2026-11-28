"""
The action inbox: everything waiting for the signed-in person, from every module, in one list for the dashboards.

Each item: {kind, title, detail, count, due (ISO date or None), urgency ('overdue' | 'soon' | 'normal'), link}. Only
what the person can act on is listed, by their roles in the active company:

  everyone      approvals they can decide (workflow), documents waiting for their signature, their tasks due within
                three days or overdue, onboarding/offboarding tasks assigned to them, their job description to
                acknowledge
  HR            profile change requests, employee documents to verify, probation reviews to decide, pay runs waiting
                for approval
  HR / payroll  bank files someone else made, statutory deposits due within a week or overdue, the payroll of last
                month still unlocked, locked runs and paid bills without a journal voucher, merit cycles someone else
                submitted

A source that fails (a module switched off, a bug) is left out with the rest still shown; it never breaks the dashboard.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.db.models import Q

from hajiri.core.auth import AuthUser, company_id_of, has_role
from hajiri.core.clock import npt_today

log = logging.getLogger('hajiri.inbox')

SOON_DAYS = 3


def _item(kind, title, link, *, detail=None, count=1, due=None, urgency='normal') -> dict:
    return {'kind': kind, 'title': title, 'detail': detail, 'count': count, 'due': due.isoformat() if due else None,
            'urgency': urgency, 'link': link}


def _approvals(user: AuthUser) -> list[dict]:
    from hajiri.workflow.service import inbox_count
    n = inbox_count(user)
    return [_item('approvals', f'{n} approval{"s" if n != 1 else ""} waiting for you', '/approvals', count=n,
                  urgency='soon')] if n else []


def _signatures(user: AuthUser) -> list[dict]:
    from hajiri.esign.services import my_requests
    out = []
    for r in my_requests(user):
        if not (r['me'] and r['me']['myTurn']):
            continue
        due = None
        urgency = 'soon'
        if r['dueOn']:
            from datetime import date
            due = date.fromisoformat(r['dueOn'])
            urgency = 'overdue' if due < npt_today() else 'soon'
        out.append(_item('sign', f"Sign {r['title']}", '/me/profile/sign', detail='Waiting for your signature',
                         due=due, urgency=urgency))
    return out


def _tasks(user: AuthUser, company_id: str) -> list[dict]:
    from hajiri.db.models import Task
    today = npt_today()
    qs = (Task.objects.for_company(company_id).filter(task_assignees__user_id=user.id, completed_at__isnull=True,
                                                      archived_at__isnull=True, due_date__isnull=False,
                                                      due_date__lte=today + timedelta(days=SOON_DAYS))
          .order_by('due_date').values('id', 'title', 'due_date', 'board_id')[:10])
    return [_item('task', t['title'], f"/tasks/{t['board_id']}", detail='Task', due=t['due_date'],
                  urgency='overdue' if t['due_date'] < today else 'soon') for t in qs]


def _lifecycle(user: AuthUser, company_id: str) -> list[dict]:
    from hajiri.db.models import LifecycleTask
    mine = Q(assignee_user_id=user.id)
    if user.employee_id:
        mine |= Q(assignee_type='employee', employee_id=user.employee_id, assignee_user__isnull=True)
    if has_role(user, 'hr'):
        mine |= Q(assignee_type='hr', assignee_user__isnull=True)
    today = npt_today()
    rows = list(LifecycleTask.objects.for_company(company_id).filter(mine, status='open')
                .order_by('due_date').values('title', 'due_date', 'employee__name_en')[:20])
    if not rows:
        return []
    overdue = [r for r in rows if r['due_date'] and r['due_date'] < today]
    first = rows[0]
    return [_item('onboarding', f'{len(rows)} onboarding or exit task{"s" if len(rows) != 1 else ""}',
                  '/employees/onboarding' if has_role(user, 'hr') else '/',
                  detail=f"Next: {first['title']} ({first['employee__name_en']})", count=len(rows),
                  due=first['due_date'], urgency='overdue' if overdue else 'normal')]


def _hr(user: AuthUser, company_id: str) -> list[dict]:
    from hajiri.db.models import EmployeeDocument, PayrollRun, ProbationReview, ProfileChangeRequest
    out = []
    n = ProfileChangeRequest.objects.for_company(company_id).filter(status='pending').count()
    if n:
        out.append(_item('change_requests', f'{n} profile change request{"s" if n != 1 else ""}', '/employees/requests', count=n))
    n = EmployeeDocument.objects.for_company(company_id).filter(status='pending').count()
    if n:
        out.append(_item('documents', f'{n} document{"s" if n != 1 else ""} to verify', '/employees/documents', count=n))
    n = ProbationReview.objects.for_company(company_id).filter(status='pending').count()
    if n:
        out.append(_item('probation', f'{n} probation review{"s" if n != 1 else ""} to decide', '/employees/onboarding',
                         count=n, urgency='soon'))
    n = PayrollRun.objects.for_company(company_id).filter(status='reviewed').count()
    if n:
        out.append(_item('payroll_approval', f'{n} pay run{"s" if n != 1 else ""} waiting for approval', '/payroll',
                         count=n, urgency='soon'))
    return out


def _finance(user: AuthUser, company_id: str) -> list[dict]:
    from datetime import date

    from hajiri.finance import banking, ledger, statutory
    out = []
    n = banking.awaiting_approval(company_id, user.id)
    if n:
        out.append(_item('bank_file', f'{n} bank file{"s" if n != 1 else ""} to approve', '/finance/bank-files', count=n,
                         urgency='soon'))
    today = npt_today()
    for c in statutory.calendar(company_id, today):
        due = date.fromisoformat(c['dueOn'])
        if c['status'] == 'overdue' or (due - today).days <= 7:
            out.append(_item('deadline', c['title'], c['link'], detail=c['detail'], due=due,
                             urgency='overdue' if c['status'] == 'overdue' else 'soon'))
    n = ledger.pending_sources(company_id)
    if n:
        out.append(_item('journals', f'{n} voucher{"s" if n != 1 else ""} to generate for accounting', '/finance/journals',
                         count=n))
    return out


ORDER = {'overdue': 0, 'soon': 1, 'normal': 2}


def _jobs(user: AuthUser, company_id: str) -> list[dict]:
    """The person's job description to acknowledge; for HR and payroll, merit cycles waiting for someone else's approval."""
    from hajiri.db.models import MeritCycle
    from hajiri.jobs.jd import pending_ack_count
    out = []
    if pending_ack_count(company_id, user.employee_id):
        out.append(_item('jd', 'Acknowledge your job description', '/me/profile/job', detail='Read it and confirm'))
    if has_role(user, 'hr', 'payroll_admin'):
        for c in (MeritCycle.objects.for_company(company_id).filter(status=MeritCycle.Status.SUBMITTED)
                  .exclude(submitted_by_id=user.id).values('id', 'name')):
            out.append(_item('merit', f"Approve increments: {c['name']}", f"/jobs/merit/{c['id']}",
                             detail='Merit cycle submitted for approval', urgency='soon'))
    return out


def inbox(user: AuthUser) -> dict:
    company_id = company_id_of(user)
    sources = [lambda: _approvals(user), lambda: _signatures(user), lambda: _tasks(user, company_id),
               lambda: _lifecycle(user, company_id), lambda: _jobs(user, company_id)]
    if has_role(user, 'hr'):
        sources.append(lambda: _hr(user, company_id))
    if has_role(user, 'hr', 'payroll_admin'):
        sources.append(lambda: _finance(user, company_id))
    items: list[dict] = []
    for src in sources:
        try:
            items.extend(src())
        except Exception:  # noqa: BLE001 - one module's failure must not empty the inbox
            log.exception('inbox source failed')
    items.sort(key=lambda i: (ORDER[i['urgency']], i['due'] or '9999-12-31'))
    return {'items': items, 'total': sum(i['count'] for i in items)}
