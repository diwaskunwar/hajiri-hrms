"""
A second person for bulk and manual attendance changes.

Attendance entered by hand, a manual punch (Fix a punch, POST /punch/manual) or an attendance upload
(POST /attendance-tools/upload/import), is recorded in attendance_change_request with who applied it. What one person
applies alone in a Nepal day is counted: rows (a manual punch, or a row of an upload), distinct people and distinct
attendance dates. A change that would take that person past the company's limits (attendance.extras.secondApproval:
by default more than 20 rows, 10 people or 5 dates) is not applied. It waits in the approval inbox for a different HR
user or administrator, who must not be one of the people it is about, and applies when approved. Within the limits a
change applies at once, as before. Splitting a file, or switching between uploads and manual punches, does not reset
the count.

Only an administrator changes the limits. Switching them off or raising a number needs a reason of at least 10
characters; the change and the reason are audited and the other administrators are told (the core/safeguards.py
pattern). A company that never saved the limits has them on with the defaults.
"""
from __future__ import annotations

from datetime import datetime, time

from django.db import connection, transaction
from django.db.models import F

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, company_id_of, has_module, has_role
from hajiri.core.clock import NPT, now, npt_today
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.core.safeguards import MIN_REASON
from hajiri.core.users import user_ids_with_role
from hajiri.core.validation import parse_uuid
from hajiri.db.models import AppUser, AttendanceChangeRequest, CompanyMembership, Employee

OBJECT_TYPE = 'attendance_change_request'
LABEL = 'Second person for bulk and manual attendance changes'
LIMIT_FIELDS = ('rows', 'employees', 'days')
FIELD_LABEL = {'enabled': 'on', 'rows': 'rows a day', 'employees': 'people a day', 'days': 'attendance dates a day'}
KIND_LABEL = {'manual_punch': 'Manual punch', 'upload': 'Attendance upload'}
Kind = AttendanceChangeRequest.Kind
Status = AttendanceChangeRequest.Status

NOBODY_ELSE = ('nobody else can approve this attendance change: add another HR user (or administrator) who can, or ask '
               f"an administrator to raise the limits of '{LABEL}' in the attendance rules and give a reason")


def limits(company_id: str) -> dict:
    from .services import extras_policy
    return extras_policy(str(company_id))['secondApproval']


def lock_maker(user_id: str) -> None:
    """Serialise one person's hand-entered changes (inside the caller's transaction), so two at once cannot both pass
    under the limit."""
    with connection.cursor() as cur:
        cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))', [f'attendance-hand-entry:{user_id}'])


def _today_start() -> datetime:
    return datetime.combine(npt_today(), time.min, tzinfo=NPT)


def applied_alone_today(company_id: str, user_id: str) -> tuple[int, set[str], set[str]]:
    """(rows, people, dates) this person applied without a second person today (Nepal time)."""
    rows, people, dates = 0, set(), set()
    for s in (AttendanceChangeRequest.objects.for_company(company_id)
              .filter(requested_by_id=user_id, status=Status.APPLIED, created_at__gte=_today_start())
              .values_list('summary', flat=True)):
        rows += int((s or {}).get('rows') or 0)
        people.update((s or {}).get('employeeIds') or [])
        dates.update((s or {}).get('dates') or [])
    return rows, people, dates


def over_limit(company_id: str, user_id: str, rows: int, employee_ids, dates) -> list[str]:
    """Which limits ('rows', 'employees', 'days') this change would pass, with what the person applied alone today."""
    lim = limits(company_id)
    if not lim['enabled']:
        return []
    done, people, days = applied_alone_today(company_id, user_id)
    total = {'rows': done + rows, 'employees': len(people | set(employee_ids)), 'days': len(days | set(dates))}
    return [k for k in LIMIT_FIELDS if total[k] > lim[k]]


def describe(over: list[str], lim: dict) -> str:
    words = {'rows': f"more than {lim['rows']} rows", 'employees': f"more than {lim['employees']} people",
             'days': f"more than {lim['days']} attendance dates"}
    return ' and '.join(words[k] for k in over)


def _summary(rows: int, employee_ids, dates) -> dict:
    return {'rows': rows, 'employeeIds': sorted({str(e) for e in employee_ids}), 'dates': sorted({str(d) for d in dates})}


def users_of(employee_ids) -> set[str]:
    """Every account that works as one of these employees (home account or group membership)."""
    ids = list({str(e) for e in employee_ids})
    if not ids:
        return set()
    homes = AppUser.objects.filter(employee_id__in=ids).values_list('id', flat=True)
    members = CompanyMembership.objects.filter(employee_id__in=ids).values_list('user_id', flat=True)
    return {str(u) for u in homes} | {str(u) for u in members}


def record_applied(*, user: AuthUser, company_id: str, kind: str, payload: dict, reason: str, rows: int, employee_ids,
                   dates, result: dict) -> str:
    """A change applied within the limits (inside the change's transaction)."""
    r = AttendanceChangeRequest.objects.create(company_id=company_id, kind=kind, payload=payload, reason=reason,
                                               requested_by_id=user.id, status=Status.APPLIED,
                                               summary=_summary(rows, employee_ids, dates), result=result)
    return str(r.id)


def request(*, user: AuthUser, company_id: str, kind: str, payload: dict, reason: str, rows: int, employee_ids, dates,
            over: list[str], body: str) -> dict:
    """Hold a change for a second person (inside the caller's transaction): the request, its approval and the answer."""
    from hajiri.workflow.service import start_workflow
    people = users_of(employee_ids)
    if not [u for u in user_ids_with_role(company_id, 'hr') if u != str(user.id) and u not in people]:
        raise ConflictError(NOBODY_ELSE)
    lim = limits(company_id)
    summary = {**_summary(rows, employee_ids, dates), 'over': over, 'limits': {k: lim[k] for k in LIMIT_FIELDS}}
    r = AttendanceChangeRequest.objects.create(company_id=company_id, kind=kind, payload=payload, reason=reason,
                                               requested_by_id=user.id, status=Status.PENDING, summary=summary)
    # The maker's own employee record is the instance's subject, so they are never offered it to approve (as for a
    # terminal command); the decision handler also refuses approvers whose own attendance is in the change.
    start_workflow(company_id=company_id, object_type=OBJECT_TYPE, object_id=str(r.id), employee_id=user.employee_id,
                   title='Second approval needed: attendance', body=body)
    audit('request', OBJECT_TYPE, actor_id=user.id, row_id=str(r.id),
          after={'kind': kind, 'rows': rows, 'employees': len(summary['employeeIds']), 'days': len(summary['dates']),
                 'over': over, 'reason': reason})
    what = 'This punch' if kind == Kind.MANUAL_PUNCH else 'This upload'
    return {'pending': True, 'requestId': str(r.id),
            'message': (f'{what} would bring the attendance you entered by hand today to {describe(over, lim)}, so it '
                        'waits for a second HR user to approve it in Approvals. Nothing changes until then.')}


# ---------------------------------------------------------------- the decision

def decided(object_id: str, state: str, ctx) -> None:
    """Workflow decision handler (inside the decision's transaction). Approval applies the change, but only from a
    different HR user or administrator whose own attendance is not in it; anything else raises and undoes the whole
    decision. The maker turning it down withdraws it. The maker is told either way."""
    from hajiri.notifications.service import notify
    r = AttendanceChangeRequest.objects.select_for_update().filter(pk=object_id).first()
    if r is None or r.status != Status.PENDING:
        raise ConflictError('this attendance change was already decided')
    actor, cid, maker = str(ctx.actor_id), str(r.company_id), str(r.requested_by_id)
    if state == 'approved':
        if actor == maker:
            raise ForbiddenError('a different HR user must approve this attendance change: you asked for it')
        if actor not in user_ids_with_role(cid, 'hr'):
            raise ForbiddenError('only HR or an administrator may approve an attendance change')
        if actor in users_of((r.summary or {}).get('employeeIds') or []):
            raise ForbiddenError('this change includes your own attendance, so another HR user must approve it')
        r.result = _apply(r, actor)
        r.status = Status.APPROVED
    else:
        r.status = Status.CANCELLED if actor == maker else Status.REJECTED
    r.decided_by_id, r.decided_at, r.decision_reason = actor, now(), ctx.reason
    r.save(update_fields=['status', 'result', 'decided_by', 'decided_at', 'decision_reason'])
    audit(str(r.status), OBJECT_TYPE, actor_id=actor, row_id=str(r.id), after={'reason': ctx.reason, 'result': r.result})
    if actor != maker:
        label = KIND_LABEL[r.kind]
        notify(company_id=cid, user_id=maker, template=f'{OBJECT_TYPE}.{r.status}',
               title=f'{label} approved' if r.status == Status.APPROVED else f'{label} not approved',
               body=(f'{label} you entered was approved and applied.' if r.status == Status.APPROVED
                     else f'{label} you entered was not approved: {ctx.reason or "no reason given"}'),
               payload={'requestId': str(r.id)})


def _apply(r: AttendanceChangeRequest, approver: str) -> dict:
    common = {'company_id': str(r.company_id), 'maker_id': str(r.requested_by_id), 'approver_id': approver,
              'request_id': str(r.id)}
    if r.kind == Kind.MANUAL_PUNCH:
        from hajiri.punch.services import apply_manual_punch
        return apply_manual_punch(body=r.payload, **common)
    from .services import apply_upload
    return apply_upload(payload=r.payload, **common)


def summarise(inst: dict) -> dict:
    """The approval inbox card: what was entered, how much, which limits it passes, why, and who entered it."""
    r = (AttendanceChangeRequest.objects.filter(pk=inst['object_id'])
         .values('kind', 'summary', 'reason', 'payload', requested_by_name=F('requested_by__name')).first())
    if not r:
        return {}
    s = r['summary'] or {}
    out = {'kind': r['kind'], 'kindLabel': KIND_LABEL[r['kind']], 'rows': s.get('rows'),
           'employees': len(s.get('employeeIds') or []), 'days': len(s.get('dates') or []), 'over': s.get('over') or [],
           'limits': s.get('limits') or {}, 'reason': r['reason'], 'requestedBy': r['requested_by_name']}
    p = r['payload'] or {}
    if r['kind'] == Kind.MANUAL_PUNCH:
        out.update({'employeeId': p.get('employeeId'), 'localDate': p.get('localDate'), 'time': p.get('time'),
                    'direction': p.get('direction'),
                    'employeeName': Employee.objects.filter(pk=p.get('employeeId')).values_list('name_en', flat=True).first()})
    else:
        out['filename'] = p.get('filename')
    return out


def makers(inst: dict) -> set[str]:
    """Who entered the change (workflow register_makers)."""
    r = AttendanceChangeRequest.objects.filter(pk=inst['object_id']).values_list('requested_by_id', flat=True).first()
    return {str(r)} if r else set()


def people_in(inst: dict) -> set[str]:
    """The accounts of the people whose attendance is in the change (workflow register_parties)."""
    s = AttendanceChangeRequest.objects.filter(pk=inst['object_id']).values_list('summary', flat=True).first() or {}
    return users_of(s.get('employeeIds') or [])


def register() -> None:
    """Wire the decision handler and the inbox summary (called from AttendanceToolsConfig.ready). The maker and the
    people in the change go through the workflow's registries as HR's own actions do (register_makers,
    register_parties), so the inbox never offers it to them; decided() checks the same rules again."""
    from hajiri.workflow.service import register_handler, register_makers, register_parties, register_summariser
    register_handler(OBJECT_TYPE, decided)
    register_summariser(OBJECT_TYPE, summarise)
    register_makers(OBJECT_TYPE, makers)
    register_parties(OBJECT_TYPE, people_in)


# ---------------------------------------------------------------- the list and withdrawing

LIST_FIELDS = ('id', 'kind', 'status', 'summary', 'reason', 'created_at', 'decided_at', 'decision_reason', 'result')


def change_requests(user: AuthUser, query: dict) -> dict:
    """GET /attendance-tools/change-requests?status=: the company's hand-entered changes, newest first (at most 100)."""
    if not has_module(user, 'attendance'):
        raise ForbiddenError('requires role hr or attendance_admin')
    qs = AttendanceChangeRequest.objects.for_company(company_id_of(user))
    status = query.get('status')
    if status:
        if status not in Status.values:
            raise BadRequestError(f"status must be one of {', '.join(Status.values)}")
        qs = qs.filter(status=status)
    out = []
    for r in qs.order_by('-created_at', '-id').values(*LIST_FIELDS, 'requested_by_id', 'payload',
                                                      requested_by_name=F('requested_by__name'),
                                                      decided_by_name=F('decided_by__name'))[:100]:
        s, p = r.pop('summary') or {}, r.pop('payload') or {}
        out.append({**r, 'id': str(r['id']), 'requested_by_id': str(r['requested_by_id']), 'rows': s.get('rows'),
                    'employees': len(s.get('employeeIds') or []), 'days': len(s.get('dates') or []),
                    'over': s.get('over') or [], 'filename': p.get('filename'),
                    'punch': ({k: p.get(k) for k in ('employeeId', 'localDate', 'time', 'direction')}
                              if r['kind'] == Kind.MANUAL_PUNCH else None),
                    'mine': str(r['requested_by_id']) == str(user.id)})
    return {'requests': out, 'limits': limits(company_id_of(user))}


def cancel(user: AuthUser, request_id: str) -> dict:
    """POST /attendance-tools/change-requests/<id>/cancel: the person who entered a waiting change withdraws it."""
    from hajiri.workflow.service import cancel_workflow
    rid = parse_uuid(str(request_id))
    with transaction.atomic():
        r = (AttendanceChangeRequest.objects.for_company(company_id_of(user)).select_for_update()
             .filter(pk=rid).first())
        if r is None:
            raise NotFoundError('attendance change not found')
        if str(r.requested_by_id) != str(user.id):
            raise ForbiddenError('only the person who entered this change can withdraw it')
        if r.status != Status.PENDING:
            raise ConflictError(f'only a change waiting for approval can be withdrawn (this one is {r.status})')
        AttendanceChangeRequest.objects.filter(pk=r.pk).update(status=Status.CANCELLED, decided_by_id=user.id,
                                                               decided_at=now())
        cancel_workflow(OBJECT_TYPE, str(r.id))
        audit('cancel', OBJECT_TYPE, actor_id=user.id, row_id=str(r.id))
    return {'ok': True}


# ---------------------------------------------------------------- changing the limits (administrators only)

def check_limits_change(user: AuthUser, before: dict, after: dict, reason: str | None) -> dict | None:
    """Refuse a change of the limits by anyone but an administrator, and switching them off or raising one without a
    reason. Returns what the audit entry records, or None when nothing changed."""
    changed = [k for k in ('enabled', *LIMIT_FIELDS) if before.get(k) != after.get(k)]
    if not changed:
        return None
    if not has_role(user, 'admin'):
        raise ForbiddenError(f"only an administrator can change '{LABEL}'")
    weakened = (before.get('enabled') and not after['enabled']) or (
        after['enabled'] and any(after[k] > (before.get(k) or 0) for k in LIMIT_FIELDS))
    if weakened and (not reason or len(reason) < MIN_REASON):
        raise BadRequestError(f"give a reason of at least {MIN_REASON} characters for switching off or raising "
                              f"'{LABEL}'; it is recorded and sent to the other administrators")
    return {'safeguards': [{'field': f'secondApproval.{k}', 'label': f'{LABEL} ({FIELD_LABEL[k]})',
                            'from': before.get(k), 'to': after[k]} for k in changed],
            'weakened': bool(weakened), 'reason': reason or None}


def notify_limits_change(company_id: str, actor: AuthUser, change: dict | None) -> int:
    """Tell every other administrator of the company what changed (and why, when it was weakened)."""
    if not change:
        return 0
    from hajiri.notifications.service import notify
    lines = '; '.join(f"{c['label']}: {c['from']} to {c['to']}" for c in change['safeguards'])
    who = actor.name or actor.email
    title = 'Safeguard weakened' if change['weakened'] else 'Safeguard changed'
    body = f'{who} changed {lines}.' + (f" Reason: {change['reason']}" if change['weakened'] else '')
    sent = 0
    for uid in user_ids_with_role(company_id, 'admin'):
        if uid == str(actor.id):
            continue
        notify(company_id=company_id, user_id=uid, template='settings.safeguard_changed', title=title, body=body,
               payload={'key': 'attendance.extras', 'fields': [c['field'] for c in change['safeguards']],
                        'weakened': change['weakened']})
        sent += 1
    return sent
