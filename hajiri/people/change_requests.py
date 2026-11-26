"""
Profile change requests. An employee proposes a new value for
one profile section (optionally with proof); HR approves it through the approval inbox and it is applied with field
history. With people.policy.makerChecker on (the default), HR's own edits of bank and ID details become
requests too, and a different HR person must approve them.

The same maker-checker carries HR's high-impact actions about someone else ("Control"): a new
salary (section 'salary', applied by payroll.services.apply_salary_request), a career event with a pay, status or
reporting effect (section 'career', applied by people.career.apply_career_request), an exit or termination recorded by
HR (section 'exit', lifecycle.service.apply_exit_request), a disciplinary decision (section 'disciplinary',
relations.services.apply_decision_request) and a calibration override (section 'calibration',
performance.reviews.apply_calibration_request). Those are HR-only: the employee and their manager do not see them while
they wait and the employee is not told when one is turned down.

Each HR action has its own approval request type (request_type(): the career kind, 'separation' or 'termination' for
exits, 'disciplinary_decision', 'calibration_override'), so a company can give each kind its own chain; profile
sections and salaries stay 'profile_change'. The HR user who raised a request never decides it (workflow
register_makers): they withdraw it instead.
"""
from __future__ import annotations

import json

from django.db.models import F, Q
from django.db.models.functions import Now

from hajiri.core.crypto import field_cipher
from hajiri.core.errors import ConflictError, ForbiddenError, NotFoundError
from hajiri.core.safeguards import no_one_else
from hajiri.db.models import Employee, ProfileChangeRequest
from hajiri.notifications.service import notify, user_ids_with_role

from .accounts import user_id_for_employee
from .profile import SECTION_LABEL, apply_section, diff_section

# What each HR action request is called in the inbox and in notices (workflow.flows.REQUEST_TYPES labels).
REQUEST_LABEL = {
    'promotion': 'Promotion', 'transfer': 'Transfer', 'designation_change': 'Designation change', 'grade_change': 'Grade change',
    'manager_change': 'Manager change', 'employment_type_change': 'Employment type change',
    'salary_revision': 'Salary revision note', 'confirmation': 'Confirmation', 'rehire': 'Rejoining',
    'separation': 'Exit', 'termination': 'Termination', 'disciplinary_decision': 'Disciplinary decision',
    'calibration_override': 'Calibration override',
}

PROFILE_CHANGE = 'profile_change'
# HR-raised requests about pay, employment and conduct: hidden from the employee until they take effect.
HR_ONLY_SECTIONS = ('salary', 'career', 'exit', 'disciplinary', 'calibration')
# The approval request types of HR actions (workflow.flows.REQUEST_TYPES): one per career kind with an effect, the two
# kinds of exit, disciplinary decisions and calibration overrides.
CAREER_REQUEST_KINDS = ('promotion', 'transfer', 'designation_change', 'grade_change', 'manager_change', 'employment_type_change',
                        'salary_revision', 'confirmation', 'rehire')
HR_ACTION_TYPES = (*CAREER_REQUEST_KINDS, 'separation', 'termination', 'disciplinary_decision', 'calibration_override')
CHANGE_TYPES = (PROFILE_CHANGE, *HR_ACTION_TYPES)
# Sections whose requests are about one record (a disciplinary case, a review): one pending request per record.
REF_SECTIONS = ('disciplinary', 'calibration')
REQ_COLS = ('id', 'company_id', 'employee_id', 'requested_by', 'section', 'summary', 'reason', 'proof_file_id', 'status',
            'decided_by', 'decided_at', 'decision_reason', 'created_at')
Status = ProfileChangeRequest.Status


def _aad(company_id: str, employee_id: str) -> str:
    return f'profile_change:{company_id}:{employee_id}'


def req_values(qs):
    """A ProfileChangeRequest queryset as rows with the TS column names (.values() gives foreign keys as ids)."""
    return qs.values(*REQ_COLS)


def req_row(r: dict | None) -> dict | None:
    if r is None:
        return None
    out = dict(r)
    for k in ('id', 'company_id', 'employee_id', 'requested_by', 'proof_file_id', 'decided_by', 'instance_id'):
        if out.get(k) is not None:
            out[k] = str(out[k])
    out['summary'] = out.get('summary') or {}
    return out


def decrypt_payload(row) -> dict:
    get = (lambda k: row[k]) if isinstance(row, dict) else (lambda k: getattr(row, k))
    return json.loads(field_cipher().decrypt(bytes(get('payload_enc')), _aad(str(get('company_id')), str(get('employee_id')))))


def request_type(section: str, value: dict | None) -> str:
    """The approval request type a change request starts (see the module docstring)."""
    value = value or {}
    if section == 'career':
        kind = value.get('kind')
        if kind == 'separation':
            return 'termination' if (value.get('details') or {}).get('separationType') == 'termination' else 'separation'
        return kind if kind in CAREER_REQUEST_KINDS else PROFILE_CHANGE
    if section == 'exit':
        return 'termination' if value.get('kind') == 'termination' else 'separation'
    if section == 'disciplinary':
        return 'disciplinary_decision'
    if section == 'calibration':
        return 'calibration_override'
    return PROFILE_CHANGE


def type_of(row) -> str:
    """The request type of a stored request (kept in its summary; older requests were all profile changes)."""
    summary = (row['summary'] if isinstance(row, dict) else row.summary) or {}
    return summary.get('type') or PROFILE_CHANGE


def instance_id_of(row) -> str | None:
    from hajiri.workflow.services import instance_for_object
    get = (lambda k: row[k]) if isinstance(row, dict) else (lambda k: getattr(row, k))
    inst = instance_for_object(type_of(row), str(get('id')))
    return inst['id'] if inst else None


def pending_requests(company_id: str):
    return ProfileChangeRequest.objects.for_company(company_id).filter(status=Status.PENDING)


def pending_for_ref(company_id: str, section: str, ref_id: str):
    """The pending request about one record (a case's decision, a review's calibration), if any."""
    return pending_requests(company_id).filter(section=section, summary__refId=str(ref_id))


def pending_exit_exists(company_id: str, employee_id: str) -> bool:
    """An exit recorded by HR, or a separation in the career history, already waits for approval."""
    return pending_requests(company_id).filter(employee_id=employee_id).filter(
        Q(section='exit') | Q(section='career', summary__kind='separation')).exists()


def accounts_of(employee_id: str) -> set[str]:
    """Every account that works as the employee: their home account and group memberships in other companies."""
    from hajiri.db.models import AppUser, CompanyMembership
    homes = AppUser.objects.filter(employee_id=employee_id).values_list('id', flat=True)
    members = CompanyMembership.objects.filter(employee_id=employee_id).values_list('user_id', flat=True)
    return {str(u) for u in homes} | {str(u) for u in members}


def second_approvers(company_id: str, requested_by: str, employee_id: str) -> list[str]:
    """HR users and administrators who could approve an HR-raised change: not its maker, not the employee it is about."""
    subject = user_id_for_employee(str(employee_id))
    return [u for u in user_ids_with_role(company_id, 'hr') if u not in (str(requested_by), subject)]


def create_change_request(*, company_id: str, employee_id: str, requested_by: str, section: str, value: dict,
                          reason: str | None = None, proof_file_id: str | None = None, by_hr: bool,
                          changes: list[dict] | None = None, ref_id: str | None = None) -> dict:
    """A pending change and its approval. `changes` (the readable from/to lines) is worked out from the stored
    profile unless the caller gives it (HR actions). `ref_id` names the one record a request is about (a disciplinary
    case, a review): one pending request per record instead of per employee and section."""
    from hajiri.workflow.services import start_workflow
    changes = diff_section(employee_id, section, value) if changes is None else changes
    if not changes:
        raise ConflictError('nothing would change; the profile already has these details')
    pending = pending_requests(company_id)
    if section in REF_SECTIONS:
        if pending_for_ref(company_id, section, ref_id).exists():
            raise ConflictError(f'a {SECTION_LABEL[section].lower()} on this record is already waiting for approval')
    elif section == 'exit' or (section == 'career' and value.get('kind') == 'separation'):
        if pending_exit_exists(company_id, employee_id):
            raise ConflictError('an exit for this employee is already waiting for approval')
        if section == 'career' and pending.filter(employee_id=employee_id, section=section).exists():
            raise ConflictError(f'a change to {SECTION_LABEL[section].lower()} is already waiting for approval')
    elif pending.filter(employee_id=employee_id, section=section).exists():
        raise ConflictError(f'a change to {SECTION_LABEL[section].lower()} is already waiting for approval')
    # Maker-checker with nobody to check: say how to unblock it instead of leaving a request nobody can approve.
    if by_hr and not second_approvers(company_id, requested_by, employee_id):
        raise ConflictError(no_one_else('makerChecker', 'approve this change'))
    object_type = request_type(section, value)
    summary = {'changes': changes, 'byHr': by_hr, 'type': object_type}
    if value.get('kind'):
        summary['kind'] = value['kind']
    if ref_id:
        summary['refId'] = str(ref_id)
    created = ProfileChangeRequest.objects.create(
        company_id=company_id, employee_id=employee_id, requested_by_id=requested_by, section=section,
        payload_enc=field_cipher().encrypt(json.dumps(value, ensure_ascii=False), _aad(company_id, str(employee_id))),
        summary=summary, reason=reason, proof_file_id=proof_file_id)
    row = req_row(req_values(ProfileChangeRequest.objects.filter(pk=created.pk)).get())
    name = Employee.objects.filter(pk=employee_id).values_list('name_en', flat=True).first()
    what = REQUEST_LABEL.get(object_type) or SECTION_LABEL[section]
    start_workflow(company_id=company_id, object_type=object_type, object_id=row['id'], employee_id=str(employee_id),
                   title='Second approval needed' if by_hr else 'Profile change to review',
                   body=f"{name or 'An employee'}: {what.lower()} ({', '.join(c['label'] for c in changes)})")
    return row


def cancel_request(row, user_id: str) -> None:
    """Withdraw a pending request and end its approval (call inside a transaction, with the row locked)."""
    from hajiri.workflow.services import cancel_workflow
    get = (lambda k: row[k]) if isinstance(row, dict) else (lambda k: getattr(row, k))
    ProfileChangeRequest.objects.filter(pk=get('id'), status=Status.PENDING).update(
        status=Status.CANCELLED, decided_at=Now(), decided_by_id=user_id)
    cancel_workflow(type_of(row), str(get('id')))


def decided(object_id: str, state: str, ctx) -> None:
    """Workflow decision handler for profile changes (runs inside the decision's transaction)."""
    row = ProfileChangeRequest.objects.select_for_update().filter(pk=object_id).first()
    if not row:
        raise NotFoundError('change request not found')
    if row.status != Status.PENDING:
        raise ConflictError(f'this change request is already {row.status}')
    if state == 'approved':
        # The rules, checked again where the change is applied (as attendance_tools.second_approval does; the inbox
        # already never offers it to these people): never whoever proposed it, never the person it is about, and only
        # HR or an administrator.
        actor = str(ctx.actor_id)
        if actor == str(row.requested_by_id):
            raise ForbiddenError('a different HR person must approve this change')
        if actor not in user_ids_with_role(str(row.company_id), 'hr'):
            raise ForbiddenError('only HR or an administrator may approve this change')
        if actor in accounts_of(str(row.employee_id)):
            raise ForbiddenError('this change is about you, so another HR user must approve it')
        _apply(row, ctx.actor_id)
    ProfileChangeRequest.objects.filter(pk=row.pk).update(status=state, decided_by_id=ctx.actor_id, decided_at=Now(),
                                                          decision_reason=ctx.reason)
    recipients = [str(row.requested_by_id)]
    emp_user = user_id_for_employee(str(row.employee_id))
    # Pay, employment and conduct changes are told to the employee by the module that applies them, never while pending.
    if emp_user and emp_user not in recipients and row.section not in HR_ONLY_SECTIONS:
        recipients.append(emp_user)
    object_type = type_of(row)
    label = REQUEST_LABEL.get(object_type) or SECTION_LABEL[row.section]
    if state == 'rejected' and ctx.reason:
        body = f'{label}: {ctx.reason}'
    elif state == 'approved':
        body = f'{label} approved and applied.' if object_type in HR_ACTION_TYPES else f'{label} updated.'
    else:
        body = f'{label}.'
    if object_type == PROFILE_CHANGE:
        title = 'Profile change approved' if state == 'approved' else 'Profile change not approved'
    else:
        title = f'{label} approved' if state == 'approved' else f'{label} not approved'
    for user_id in recipients:
        if user_id == str(ctx.actor_id):
            continue
        notify(company_id=str(row.company_id), user_id=user_id, template=f'{object_type}.{state}', title=title, body=body,
               payload={'requestId': str(row.id)})


def _apply(row: ProfileChangeRequest, actor_id: str) -> None:
    """Put an approved request into effect, recorded against the approver with the maker named."""
    common = {'company_id': str(row.company_id), 'employee_id': str(row.employee_id), 'value': decrypt_payload(row),
              'actor_id': actor_id}
    if row.section == 'salary':
        from hajiri.payroll.services import apply_salary_request
        apply_salary_request(**common, requested_by=str(row.requested_by_id), request_id=str(row.id))
    elif row.section == 'career':
        from .career import apply_career_request
        apply_career_request(**common, requested_by=str(row.requested_by_id), request_id=str(row.id))
    elif row.section == 'exit':
        from hajiri.lifecycle.service import apply_exit_request
        apply_exit_request(**common, requested_by=str(row.requested_by_id), request_id=str(row.id))
    elif row.section == 'disciplinary':
        from hajiri.relations.services import apply_decision_request
        apply_decision_request(**common, requested_by=str(row.requested_by_id), request_id=str(row.id))
    elif row.section == 'calibration':
        from hajiri.performance.reviews import apply_calibration_request
        apply_calibration_request(**common, requested_by=str(row.requested_by_id), request_id=str(row.id))
    else:
        apply_section(**common, section=row.section, source='change_request', ref_id=str(row.id))


def summarise(inst: dict) -> dict:
    row = (ProfileChangeRequest.objects.filter(pk=inst['object_id'])
           .values('section', 'summary', 'reason', 'proof_file_id', requested_by_name=F('requested_by__name')).first())
    if not row:
        return {}
    summary = row['summary'] or {}
    object_type = summary.get('type') or PROFILE_CHANGE
    return {
        'section': row['section'], 'sectionLabel': REQUEST_LABEL.get(object_type) or SECTION_LABEL[row['section']],
        'changes': summary.get('changes') or [], 'reason': row['reason'], 'hasProof': bool(row['proof_file_id']),
        'requestedBy': row['requested_by_name'], 'byHr': bool(summary.get('byHr')),
        **({'refId': summary['refId']} if summary.get('refId') else {}),
    }


def hr_only(inst: dict) -> bool:
    """An HR-raised request about pay, employment or conduct: not readable by the employee it is about or their manager."""
    return ProfileChangeRequest.objects.filter(pk=inst['object_id'], section__in=HR_ONLY_SECTIONS).exists()


def makers(inst: dict) -> set:
    """Whoever raised the request (for an employee's own request, the employee, who is its subject anyway)."""
    r = ProfileChangeRequest.objects.filter(pk=inst['object_id']).values_list('requested_by_id', flat=True).first()
    return {str(r)} if r else set()


def _card(item: dict) -> dict:
    """The server-rendered inbox card of an HR action (as the profile change card)."""
    s = item.get('summary') or {}
    extra = [f"{c.get('label')}: {c.get('to') if c.get('to') is not None else '(cleared)'}" if c.get('from') is None
             else f"{c.get('label')}: {c.get('from')} → {c.get('to') if c.get('to') is not None else '(cleared)'}"
             for c in (s.get('changes') or [])[:4]]
    if s.get('reason'):
        extra.append(f"“{s['reason']}”")
    return {'main': f"{s.get('sectionLabel') or 'HR action'} (second approval)", 'extra': extra}


def register() -> None:
    """Wire the decision handler, the inbox summary, who may read it and who made it (called from PeopleConfig.ready)
    for profile changes and every HR action type."""
    from hajiri.workflow.services import (register_card, register_handler, register_makers, register_restricted,
                                          register_summariser)
    for object_type in CHANGE_TYPES:
        register_handler(object_type, decided)
        register_summariser(object_type, summarise)
        register_restricted(object_type, hr_only)
        register_makers(object_type, makers)
        if object_type != PROFILE_CHANGE:
            register_card(object_type, _card)
