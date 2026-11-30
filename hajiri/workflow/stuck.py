"""Stuck approvals: requests waiting longer than they should, for HR to see and move on.

* `stuck(user, hours)`: every pending request of the company waiting at least `hours` (default 48) at its current step,
  oldest first, with who it is waiting on and for how long.
* `reassign(user, instance_id, user_id, reason)`: the current step of that one request is given to a named person
  (another manager, HR, a deputy). The flow itself is not changed; the request records the move (routing), the audit
  log keeps it, the old notices are cleared and the new approver is told.
"""
from __future__ import annotations

from datetime import datetime, timezone

from django.db import transaction
from django.db.models import DateTimeField, ExpressionWrapper, F
from django.db.models.functions import Now
from rest_framework import serializers

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, company_id_of, has_role
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.core.validation import plain, validate
from hajiri.db.models import AppUser, WorkflowInstance

from . import service
from .flows import step_label


def _hr(user: AuthUser) -> str:
    if not has_role(user, 'hr'):
        raise ForbiddenError('requires role hr')
    return company_id_of(user)


def _names(company_id: str, ids) -> dict[str, str]:
    return {str(i): n for i, n in AppUser.objects.for_company(company_id).filter(pk__in=list(ids)).values_list('id', 'name')}


def stuck(user: AuthUser, hours: float = 48) -> dict:
    cid = _hr(user)
    from datetime import timedelta
    cutoff = ExpressionWrapper(Now() - timedelta(hours=max(1.0, float(hours))), output_field=DateTimeField())
    rows = [service._inst(r) for r in (WorkflowInstance.objects.for_company(cid)
                                         .filter(state=service.State.PENDING, created_at__lt=cutoff)
                                         .order_by('created_at', 'id')
                                         .values(*service.INSTANCE_FIELDS, emp_code=F('employee__emp_code'),
                                                 name_en=F('employee__name_en'), name_ne=F('employee__name_ne'))[:300])]
    cards = service.summaries(rows) if rows else {}
    who = {r['id']: service.step_approvers(r) for r in rows}
    names = _names(cid, {u for v in who.values() for u in v})
    now = datetime.now(timezone.utc)
    cache: dict = {}
    items = []
    for r in rows:
        step = service._current_step(r)
        created = r['created_at'] if isinstance(r['created_at'], datetime) else datetime.fromisoformat(str(r['created_at']))
        items.append({
            'instanceId': r['id'], 'objectType': r['object_type'], 'employee': service._employee_of(r),
            'summary': cards.get(r['id']), 'step': r['current_step'] + 1, 'totalSteps': len(r['steps']),
            'stepLabel': step_label(step) if step else None,
            'waitingOn': [names.get(u, 'Someone') for u in who[r['id']]] or ['Nobody (HR decides)'],
            'waitingHours': round((now - created).total_seconds() / 3600),
            # HR may decide reporting-line steps itself (service.can_act), so the card offers Approve/Reject too.
            'canDecide': service.can_act(user, r, cache),
        })
    return {'hours': hours, 'items': items}


class ReassignIn(serializers.Serializer):
    userId = serializers.UUIDField()
    reason = serializers.CharField(min_length=3, max_length=500)


def reassign(user: AuthUser, instance_id: str, body: dict) -> dict:
    cid = _hr(user)
    b = plain(validate(ReassignIn, body))
    new_id = str(b['userId'])
    with transaction.atomic():
        inst = service._inst(WorkflowInstance.objects.for_company(cid).select_for_update().filter(pk=service.as_uuid(instance_id))
                             .values(*service.INSTANCE_FIELDS).first())
        if not inst:
            raise NotFoundError('request not found')
        if inst['state'] != service.State.PENDING:
            raise ConflictError(f"request already {inst['state']}")
        if not AppUser.objects.for_company(cid).filter(pk=new_id, status='active').exists():
            raise BadRequestError('choose an active person of this company')
        if new_id in service.party_users(inst) or new_id in service.maker_users(inst):
            raise BadRequestError('that person is part of this request and cannot decide it')
        employee_user = AppUser.objects.for_company(cid).filter(employee_id=inst.get('employee_id')).values_list('id', flat=True).first() \
            if inst.get('employee_id') else None
        if employee_user and str(employee_user) == new_id:
            raise BadRequestError('nobody decides their own request')
        i = inst['current_step']
        old = inst['steps'][i]
        steps = list(inst['steps'])
        steps[i] = {'kind': 'user', 'role': old.get('role') or 'manager', 'userId': new_id,
                    'label': f"{step_label(old)} (moved)", **({'minAmount': old['minAmount']} if old.get('minAmount') is not None else {})}
        WorkflowInstance.objects.for_company(cid).filter(pk=inst['id']).update(steps=steps)
        name = _names(cid, [new_id]).get(new_id, 'someone')
        service._append_routing(inst['id'], [{'step': i, 'at': service._iso_ms(datetime.now(timezone.utc)),
                                              'notes': [f'Moved to {name} by HR: {b["reason"]}']}])
        from hajiri.notifications.service import clear_done
        clear_done(cid, instance_id=inst['id'], step=i)
        audit('reassign', inst['object_type'], actor_id=user.id, row_id=str(inst['object_id']),
              before={'step': old}, after={'instanceId': inst['id'], 'step': i, 'to': new_id, 'reason': b['reason']})
        service._notify_step_approvers({**inst, 'steps': steps}, 'Approval needed',
                                       f"{inst['object_type'].replace('_', ' ', 1)} was moved to you to decide")
    return {'instanceId': inst['id'], 'movedTo': name}
