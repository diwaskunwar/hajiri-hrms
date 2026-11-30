"""
Where a notification takes you when you click it.

Every notification has a template ('leave.approved', 'tasks.mention', ...) and a payload of ids. This turns them into
the page that deals with it, for the person reading it: something waiting for their decision opens Approvals; their own
request opens their own page; HR-side items open the HR page. A payload may also carry its own 'link'.
Unknown templates fall back to the notifications list (None).
"""
from __future__ import annotations

from collections.abc import Iterable



def _is(roles: Iterable[str], *wanted: str) -> bool:
    r = set(roles or ())
    return bool(r & {'admin', 'owner', *wanted})


def link_for(template: str, payload: dict | None, roles: Iterable[str] = ()) -> str | None:
    p = payload or {}
    if isinstance(p.get('link'), str) and p['link'].startswith('/'):
        return p['link']
    t = template or ''
    head, _, rest = t.partition('.')
    state = t.rsplit('.', 1)[-1]
    hr = _is(roles, 'hr')

    # Something waiting for a decision (a request, its reminder or escalation): straight to that request on Approvals.
    if t in ('workflow.sla', 'workflow.escalation') or (state in ('pending', 'applied', 'escalated') and head != 'hiring'):
        return f"/approvals?open={p['instanceId']}" if p.get('instanceId') else '/approvals'
    if head == 'clock':
        return '/'
    if head == 'tasks':
        return f"/tasks?open={p['taskId']}" if p.get('taskId') else '/tasks'
    if head == 'leave':
        return '/me/leave'
    if head in ('regularisation', 'attendance_change_request', 'ot'):
        return '/me/attendance'
    if head in ('timesheet', 'time'):
        return '/me/timesheet'
    if head == 'tax_declaration' or t == 'payroll.cit_applied':
        return '/me/payslips/tax'
    if t == 'payslip.published':
        return f"/me/payslips/{p['payslipId']}" if p.get('payslipId') else '/me/payslips'
    if head == 'payroll':
        return '/payroll' if _is(roles, 'hr', 'payroll_admin') else '/me/payslips'
    if head == 'esign':
        return '/me/profile/sign'
    if head in ('document', 'letter', 'letter_request', 'policy'):
        return '/me/profile/documents'
    if head == 'review':
        return '/performance/reviews' if t == 'review.calibration' and hr else '/me/growth/reviews'
    if head == 'one_on_one':
        return '/me/growth/one-on-ones'
    if head == 'learning':
        return '/me/growth/learning'
    if head == 'goal':
        return '/me/growth'
    if head == 'helpdesk':
        return '/helpdesk' if hr and t != 'helpdesk.ticket.resolved' else '/me/help'
    if head == 'relations':
        kind = rest.split('.', 1)[0]
        if kind == 'grievance':
            return '/relations' if hr else '/me/help/grievances'
        if kind == 'disciplinary':
            return '/relations/disciplinary' if hr else '/me/profile/conduct'
        if kind == 'kye':
            return '/relations/kye' if hr else '/me/profile'
        if kind == 'device':
            return '/relations/devices' if hr else '/me/attendance/devices'
        if kind == 'assignment':
            return '/relations/assignments' if hr else '/me/profile'
        return '/relations' if hr else '/me/profile'
    if head == 'lifecycle':
        kind = rest.split('.', 1)[0]
        if kind in ('exit', 'resignation'):
            return '/employees/exits' if hr else '/me/profile'
        if kind in ('probation', 'probation_review', 'probation_extended', 'confirmed'):
            return '/employees/onboarding' if hr else '/me/profile'
        if kind == 'asset':
            return '/me/profile'
        return '/employees/onboarding' if hr and t != 'lifecycle.buddy' else '/'
    if head in ('hiring', 'job_offer'):
        if p.get('jobId') and p.get('applicationId'):
            return f"/hiring/pipeline?job={p['jobId']}&candidate={p['applicationId']}"
        return f"/hiring/pipeline?job={p['jobId']}" if p.get('jobId') else '/hiring/pipeline'
    if head == 'job_requisition':
        return '/hiring/requisitions'
    if head in ('expense_claim', 'expense'):
        return '/me/claims'
    if head in ('travel', 'travel_settlement'):
        return '/me/claims/travel'
    if head in ('roster', 'shift_swap'):
        return '/me/attendance/roster'
    if head == 'attendance':
        return '/attendance'
    if head in ('device', 'device_command'):
        return '/settings/devices'
    if head == 'security':
        return '/me/profile/security'
    if head == 'people':
        return '/me/profile'
    if head == 'privacy':
        return '/settings' if hr else '/me/profile/privacy'
    if head == 'settings':
        return '/settings'
    if head == 'reports':
        return '/dashboard'
    if head == 'group':
        return '/group'
    if head in ('announcement', 'survey', 'engage'):
        return '/engage'
    return None
