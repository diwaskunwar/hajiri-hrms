"""
Overtime: pre-approval requests that go through the approval workflow, and
the OT slips the attendance engine detects, which HR or the line manager approves, rejects or converts to substitute
leave. Only approved minutes reach payroll. Labour Act 2074 Sec 30(1) caps overtime at 4 h a day and 24 h a week;
settings never relax it.

Route-level functions take the signed-in user and the TS request body or query (camelCase keys) and return the TS
response shape, so the JSON API and the pages share every rule and message.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import Case, Exists, F, FloatField, OuterRef, Q, Subquery, Sum, When
from django.db.models.fields.json import KT
from django.db.models.functions import Cast, Coalesce, Now

from hajiri.attendance.service import enqueue_recompute, policy_from_settings
from hajiri.core.audit import audit
from hajiri.core.auth import MODULE_ROLES, AuthUser, company_id_of, has_module, has_role, manages
from hajiri.core.bsdate import bs_label, bs_month_name
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.core.scoping import get_or_404
from hajiri.core.settings_store import get_setting
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.db.models import ApprovalAction, AttendanceDay, Employee, OtRequest, OtSlip, PayrollRun
from hajiri.leave.services import credit_comp_off
from hajiri.notifications.service import notify, user_id_for_employee
from hajiri.workflow.service import (DecisionContext, assert_manages, can_act, cancel_workflow, get_instance,
                                     register_handler, start_workflow)

from .filters import OtRequestFilter, OtSlipFilter
from .serializers import (CAP_DAY_MIN, CAP_WEEK_MIN, OtApproveSlipIn, OtBulkApproveSlipsIn, OtBulkRequestIn,
                          OtCompOffIn, OtRegisterQueryIn, OtRejectSlipIn, OtRequestIn, OtRequestPatchIn,
                          OtRequestsQueryIn, OtSlipsQueryIn, OtUnapprovedQueryIn)

__all__ = ['CAP_DAY_MIN', 'CAP_WEEK_MIN', 'SLIP_REVIEWERS', 'REGISTER_COLUMNS', 'week_start', 'apply_ot_decision',
           'past_window_days', 'ot_policy', 'get_policy', 'create_request', 'create_requests', 'update_request',
           'requests_queryset', 'list_requests', 'cancel_request', 'unapproved', 'slips_queryset', 'list_slips',
           'slip_for', 'approve_slip', 'bulk_approve_slips', 'reject_slip', 'comp_off_days', 'comp_off_slip',
           'choose_substitute_leave',
           'late_pay_note', 'register', 'register_csv']

ReqStatus = OtRequest.Status
SlipStatus = OtSlip.Status

SLIP_REVIEWERS = (*MODULE_ROLES['attendance'], 'manager')
REGISTER_COLUMNS = ('emp_code', 'name_en', 'local_date', 'bs_date', 'day_type', 'detected_min', 'approved_min',
                    'multiplier', 'status')
REQUEST_FIELDS = ('id', 'employee_id', 'emp_code', 'name_en', 'local_date', 'requested_min', 'approved_min', 'reason',
                  'status', 'workflow_instance_id', 'created_at', 'decided_at')
SLIP_FIELDS = ('id', 'employee_id', 'emp_code', 'name_en', 'local_date', 'detected_min', 'approved_min', 'multiplier',
               'day_type', 'status', 'posted_payslip_id', 'reviewed_by', 'reviewed_at', 'created_at')
# Added to the rows: the overtime found on the request's day, and the pre-approval and pay-run state of a slip's day.
REQUEST_LINKS = ('slip_id', 'slip_status', 'detected_min', 'day_ot_min')
SLIP_LINKS = ('request_id', 'request_status', 'preapproved_min', 'pay_run_status')
# Pre-approvals that hold minutes of the weekly cap and block a second request for the same day.
OPEN_REQUEST = (ReqStatus.PENDING, ReqStatus.APPROVED)


def _require_role(user: AuthUser, *roles: str) -> None:
    if not has_role(user, *roles):
        raise ForbiddenError(f"requires role {' or '.join(roles)}")


def _number(x: float | int):
    """A whole number as int, so JSON writes 1 rather than 1.0 (the TS API's numbers)."""
    return int(x) if float(x).is_integer() else x


def week_start(d: str) -> str:
    """The Sunday that starts the week of an ISO date."""
    day = date.fromisoformat(d)
    return (day - timedelta(days=(day.weekday() + 1) % 7)).isoformat()


def _with_employee(qs):
    return qs.annotate(emp_code=F('employee__emp_code'), name_en=F('employee__name_en'))


def _assert_in_company(company_id: str, employee_id: str) -> None:
    """An employee id from a query or body must be of the active company; another company's is not found."""
    if not Employee.objects.for_company(company_id).filter(pk=employee_id).exists():
        raise NotFoundError('employee not found')


def _latest_days():
    """attendance_day rows that are the newest computed version of their day (the v_attendance_latest view)."""
    newer = AttendanceDay.objects.filter(employee=OuterRef('employee'), local_date=OuterRef('local_date'),
                                         version__gt=OuterRef('version'))
    return AttendanceDay.objects.exclude(Exists(newer))


# ---------------------------------------------------------------- decision handler (workflow)

def apply_ot_decision(request_id: str, state: str, ctx: DecisionContext) -> None:
    """An approved pre-approval is capped at the request and at the company's daily cap (never above 4 h); the day is
    recomputed and the employee told."""
    o = (OtRequest.objects.select_for_update(of=('self',)).annotate(company_id=F('employee__company_id'))
         .filter(pk=request_id).first())
    if not o:
        raise NotFoundError('OT request not found')
    if o.status != ReqStatus.PENDING:
        raise ConflictError(f'request already {o.status}')
    approved = None
    if state == ReqStatus.APPROVED:
        raw = (ctx.payload or {}).get('approvedMin')
        asked = raw if isinstance(raw, (int, float)) and not isinstance(raw, bool) else o.requested_min
        approved = _number(min(o.requested_min, max(0, asked), ot_policy(str(o.company_id))['capDayMin']))
    OtRequest.objects.filter(pk=o.pk).update(status=state, approved_min=approved, decided_at=Now())
    employee_id = str(o.employee_id)
    if state == ReqStatus.APPROVED:
        enqueue_recompute([(employee_id, o.local_date.isoformat())], 'ot_preapproved')
    outcome = f'{approved} minutes approved' if state == ReqStatus.APPROVED else 'rejected'
    notify(company_id=str(o.company_id), user_id=user_id_for_employee(employee_id), employee_id=employee_id,
           template=f'ot.{state}', title='Overtime approved' if state == ReqStatus.APPROVED else 'Overtime rejected',
           body=f"Overtime on {bs_label(o.local_date)}: {outcome}{f' ({ctx.reason})' if ctx.reason else ''}.",
           payload={'requestId': str(request_id)}, channels=['push'])


register_handler('ot_request', apply_ot_decision)


# ---------------------------------------------------------------- the company's overtime rules

def past_window_days(company_id: str) -> int | float:
    """How many days back an employee may ask for overtime (attendance.policy otPastDatedDays, default 7)."""
    policy = get_setting(company_id, 'attendance.policy') or {}
    w = policy.get('otPastDatedDays') if isinstance(policy, dict) else None
    return w if isinstance(w, (int, float)) and not isinstance(w, bool) else 7


def ot_policy(company_id: str) -> dict:
    """The overtime rules in force for a company, as the attendance engine reads them (attendance.policy): whether
    pre-approval is required, the daily and weekly caps (the Labour Act 2074 Sec 30(1) maxima, which a policy may lower
    but never raise), the detection threshold and rounding, the past-dated window and what work on a day off earns."""
    raw = get_setting(company_id, 'attendance.policy') or {}
    p = policy_from_settings(raw if isinstance(raw, dict) else {})
    return {'requirePreapproval': p.ot.require_preapproval, 'capDayMin': _number(p.ot.cap_day_min),
            'capWeekMin': _number(p.ot.cap_week_min), 'statutoryCapDayMin': CAP_DAY_MIN,
            'statutoryCapWeekMin': CAP_WEEK_MIN, 'minThresholdMin': _number(p.ot.min_threshold_min),
            'roundingMin': _number(p.ot.rounding_min), 'pastDatedDays': _number(past_window_days(company_id)),
            'holidayWork': p.holiday_work}


def get_policy(user: AuthUser) -> dict:
    """GET /ot/policy -> {'policy'}: the caps and rules the request and review screens show and enforce, so no screen
    hard-codes them."""
    return {'policy': ot_policy(company_id_of(user))}


# ---------------------------------------------------------------- pre-approval requests

def _week_used(company_id: str, employee_id: str, local_date: str, exclude_id: str | None = None) -> int:
    """Minutes of the week already worked or held by open requests, leaving out the day being asked for (and the
    request being edited)."""
    ws = date.fromisoformat(week_start(local_date))
    week = {'employee_id': employee_id, 'local_date__gte': ws, 'local_date__lt': ws + timedelta(days=7)}
    day = date.fromisoformat(local_date)
    done = (_latest_days().for_company(company_id).filter(**week).exclude(local_date=day)
            .aggregate(n=Coalesce(Sum('ot_min'), 0))['n'])
    held = OtRequest.objects.for_company(company_id).filter(status__in=OPEN_REQUEST, **week).exclude(local_date=day)
    if exclude_id:
        held = held.exclude(pk=exclude_id)
    held = held.aggregate(n=Coalesce(Sum(Coalesce('approved_min', 'requested_min')), 0))['n']
    return max(int(done), int(held))


def _day_cap_message(cap) -> str:
    if cap >= CAP_DAY_MIN:
        return f'overtime may not exceed {CAP_DAY_MIN} minutes (4 hours) per day (Sec 30(1))'
    return (f'overtime may not exceed {_number(cap)} minutes per day under the company policy '
            '(the legal limit is 4 hours, Sec 30(1))')


def _check_request(user: AuthUser, company_id: str, employee_id: str, local_date: str, requested_min: int,
                   policy: dict, exclude_id: str | None = None) -> None:
    """The rules a pre-approval meets when it is asked for and again whenever it is edited: the company's daily and
    weekly caps, the past-dated window for self-service, and one open request per day."""
    if requested_min > policy['capDayMin']:
        raise BadRequestError(_day_cap_message(policy['capDayMin']))
    used = _week_used(company_id, employee_id, local_date, exclude_id)
    if used + requested_min > policy['capWeekMin']:
        if policy['capWeekMin'] >= CAP_WEEK_MIN:
            raise BadRequestError(f'weekly overtime cap of 24 hours would be exceeded ({used} minutes already this week)')
        raise BadRequestError(f"the company's weekly overtime cap of {_number(policy['capWeekMin'])} minutes would be "
                              f'exceeded ({used} minutes already this week)')
    window = policy['pastDatedDays']
    age = (npt_today() - date.fromisoformat(local_date)).days
    if age > window and not has_module(user, 'attendance'):
        raise BadRequestError(f'past-dated overtime requests are limited to {_number(window)} days')
    same_day = OtRequest.objects.filter(employee_id=employee_id, local_date=local_date, status__in=OPEN_REQUEST)
    if exclude_id:
        same_day = same_day.exclude(pk=exclude_id)
    if same_day.exists():
        raise ConflictError('an overtime request already exists for that day')


def _lock_employee(employee_id: str) -> None:
    """Serialise one employee's requests (a lock on the employee row), so two at once cannot both pass the
    one-per-day and weekly-cap checks."""
    list(Employee.objects.select_for_update(no_key=True).filter(pk=employee_id).values_list('pk', flat=True))


def _create_one(user: AuthUser, company_id: str, employee_id: str, local_date: str, requested_min: int,
                reason: str | None, policy: dict, audited: dict) -> str:
    emp = get_or_404(Employee.objects.only('id', 'ot_eligible'), company_id, 'employee not found', pk=employee_id)
    if employee_id != user.employee_id:
        assert_manages(user, employee_id, 'attendance')
    if not emp.ot_eligible:
        raise BadRequestError('employee grade is not overtime-eligible (Sec 31(2) basis must be documented)')
    _check_request(user, company_id, employee_id, local_date, requested_min, policy)
    with transaction.atomic():
        _lock_employee(employee_id)
        _check_request(user, company_id, employee_id, local_date, requested_min, policy)
        req = OtRequest.objects.create(employee_id=employee_id, local_date=local_date, requested_min=requested_min,
                                       reason=reason, created_by_id=user.id)
        rid = str(req.id)
        inst = start_workflow(company_id=company_id, object_type='ot_request', object_id=rid, employee_id=employee_id,
                              title='Overtime pre-approval',
                              body=f"{requested_min} minutes on {local_date}{f': {reason}' if reason else ''}")
        OtRequest.objects.filter(pk=req.pk).update(workflow_instance_id=inst['id'])
        audit('create', 'ot_request', actor_id=user.id, row_id=rid, after={**audited, 'employeeId': employee_id})
    return rid


def create_request(user: AuthUser, body: dict) -> dict:
    """POST /ot/requests -> {'id'}. The employee themself, their manager, or HR / attendance admin for anyone."""
    b = plain(validate(OtRequestIn, body))
    cid = company_id_of(user)
    employee_id = b.get('employeeId') or user.employee_id
    if not employee_id:
        raise BadRequestError('employeeId required')
    return {'id': _create_one(user, cid, employee_id, b['localDate'], b['requestedMin'], b.get('reason'), ot_policy(cid), b)}


def create_requests(user: AuthUser, body: dict) -> dict:
    """POST /ot/requests/bulk {employeeIds, localDate, requestedMin, reason?} -> {'results': [{'employeeId', 'id'} |
    {'employeeId', 'error'}]}: a supervisor asks for the same overtime for several people of a crew; each
    request is filed, or refused with its reason, on its own."""
    b = plain(validate(OtBulkRequestIn, body))
    cid = company_id_of(user)
    policy = ot_policy(cid)
    audited = {k: b[k] for k in ('localDate', 'requestedMin', 'reason') if b.get(k) is not None}
    results = []
    for eid in dict.fromkeys(b['employeeIds']):
        try:
            rid = _create_one(user, cid, eid, b['localDate'], b['requestedMin'], b.get('reason'), policy,
                              {**audited, 'bulk': True})
        except (BadRequestError, ConflictError, ForbiddenError, NotFoundError) as e:
            results.append({'employeeId': eid, 'error': e.message})
            continue
        results.append({'employeeId': eid, 'id': rid})
    return {'results': results}


def update_request(user: AuthUser, request_id: str, body: dict) -> dict:
    """PATCH /ot/requests/:id {localDate?, requestedMin?, reason?} -> {'ok'}: a pending request is corrected before
    anyone decides it, under the same rules as a new one. Whoever may ask for the employee may correct it."""
    rid = parse_uuid(request_id)
    b = plain(validate(OtRequestPatchIn, body or {}))
    if not b:
        raise BadRequestError('give localDate, requestedMin or reason to change')
    cid = company_id_of(user)
    with transaction.atomic():
        o = OtRequest.objects.for_company(cid).select_for_update(of=('self',)).filter(pk=rid).first()
        if not o:
            raise NotFoundError('request not found')
        employee_id = str(o.employee_id)
        assert_manages(user, employee_id, 'attendance')
        if o.status != ReqStatus.PENDING:
            raise ConflictError(f'only pending requests can be changed (status {o.status})')
        if o.workflow_instance_id and ApprovalAction.objects.filter(instance_id=o.workflow_instance_id).exists():
            raise ConflictError('an approver already decided a step of this request; cancel it and ask again')
        before = {'localDate': o.local_date.isoformat(), 'requestedMin': o.requested_min, 'reason': o.reason}
        after = {**before, **b}
        if after != before:
            _lock_employee(employee_id)
            _check_request(user, cid, employee_id, after['localDate'], after['requestedMin'], ot_policy(cid), exclude_id=rid)
            OtRequest.objects.filter(pk=rid).update(local_date=after['localDate'], requested_min=after['requestedMin'],
                                                    reason=after['reason'])
            audit('update', 'ot_request', actor_id=user.id, row_id=str(rid), before=before,
                  after={**after, 'employeeId': employee_id})
    return {'ok': True}


def _slip_value(field: str):
    """A column of the overtime slip of the same employee and day (there is at most one)."""
    return Subquery(OtSlip.objects.filter(employee_id=OuterRef('employee_id'), local_date=OuterRef('local_date'))
                    .values(field)[:1])


def _day_value(key: str):
    """A number from the `ot` result of the day's latest attendance version (e.g. the raw minutes the engine saw)."""
    return Subquery(_latest_days().filter(employee_id=OuterRef('employee_id'), local_date=OuterRef('local_date'))
                    .annotate(v=Cast(KT(f'ot__{key}'), FloatField())).values('v')[:1])


def requests_queryset(user: AuthUser, query: dict):
    """The requests GET /ot/requests may show this user, newest day first, as a values() queryset. Each row carries
    the overtime found on that day (the slip and the raw minutes the engine saw), so a request and the detected
    overtime it covers are read together."""
    q = plain(validate(OtRequestsQueryIn, query))
    scope = q.get('scope') or ('all' if has_module(user, 'attendance') else 'team' if has_role(user, 'manager') else 'own')
    if scope == 'all' and not has_module(user, 'attendance'):
        raise ForbiddenError('scope all requires HR')
    cid = company_id_of(user)
    if q.get('employeeId'):
        _assert_in_company(cid, q['employeeId'])
        assert_manages(user, q['employeeId'], 'attendance')
    qs = OtRequestFilter(q, queryset=OtRequest.objects.for_company(cid)).qs
    me = user.employee_id
    if scope == 'own':
        qs = qs.filter(employee_id=me) if me else qs.none()
    elif scope == 'team':
        qs = qs.filter(Q(manages(me, F('employee_id'))) | Q(employee_id=me)) if me else qs.none()
    return (_with_employee(qs).annotate(slip_id=_slip_value('id'), slip_status=_slip_value('status'),
                                        detected_min=_slip_value('detected_min'), day_ot_min=_day_value('rawMinutes'))
            .order_by('-local_date', '-id').values(*REQUEST_FIELDS, *REQUEST_LINKS))


def list_requests(user: AuthUser, query: dict) -> list[dict]:
    """GET /ot/requests -> the rows of {'requests'}. HR sees everyone, a manager their team, others their own. A
    pending row says whether this user may decide it (the approval rules: never their own, never two steps) and
    whether it can still be corrected."""
    rows = list(requests_queryset(user, query)[:500])
    cache: dict = {}
    pending = [r for r in rows if r['status'] == ReqStatus.PENDING and r['workflow_instance_id']]
    decided = set(ApprovalAction.objects.filter(instance_id__in=[r['workflow_instance_id'] for r in pending])
                  .values_list('instance_id', flat=True)) if pending else set()
    for r in rows:
        r['day_ot_min'] = None if r['day_ot_min'] is None else _number(r['day_ot_min'])
        inst = get_instance(r['workflow_instance_id']) if r in pending else None
        r['can_decide'] = bool(inst) and can_act(user, inst, cache)
        r['can_edit'] = r['status'] == ReqStatus.PENDING and r['workflow_instance_id'] not in decided
    return rows


def cancel_request(user: AuthUser, request_id: str) -> dict:
    """POST /ot/requests/:id/cancel: a pending request is withdrawn and its approval ends."""
    rid = parse_uuid(request_id)
    o = get_or_404(OtRequest.objects.only('id', 'employee_id', 'status'), company_id_of(user), 'request not found', pk=rid)
    assert_manages(user, str(o.employee_id), 'attendance')
    if o.status != ReqStatus.PENDING:
        raise ConflictError(f'only pending requests can be cancelled (status {o.status})')
    with transaction.atomic():
        if not OtRequest.objects.filter(pk=rid, status=ReqStatus.PENDING).update(status=ReqStatus.CANCELLED, decided_at=Now()):
            raise ConflictError('request was decided in the meantime')
        cancel_workflow('ot_request', rid)
        audit('cancel', 'ot_request', actor_id=user.id, row_id=str(rid), after={'employeeId': str(o.employee_id)})
    return {'ok': True}


def unapproved(user: AuthUser, query: dict) -> dict:
    """GET /ot/unapproved -> {'days': [...]}: days whose overtime the engine set to zero because no pre-approval was
    filed (flag OTPreapprovalMissing), with the raw minutes, for days without an open request. The employee asks for
    approval from here, a manager for their team and HR for anyone; approving it recomputes the day."""
    q = plain(validate(OtUnapprovedQueryIn, query))
    cid = company_id_of(user)
    scope = q.get('scope') or ('all' if has_module(user, 'attendance') else 'team' if has_role(user, 'manager') else 'own')
    if scope == 'all' and not has_module(user, 'attendance'):
        raise ForbiddenError('scope all requires HR')
    me = user.employee_id
    to = q.get('to') or npt_today().isoformat()
    frm = q.get('from') or (date.fromisoformat(to) - timedelta(days=30)).isoformat()
    open_request = OtRequest.objects.filter(employee_id=OuterRef('employee_id'), local_date=OuterRef('local_date'),
                                            status__in=OPEN_REQUEST)
    qs = (_latest_days().for_company(cid).filter(local_date__range=(frm, to), flags__contains=[{'kind': 'OTPreapprovalMissing'}])
          .exclude(Exists(open_request)))
    if q.get('employeeId'):
        _assert_in_company(cid, q['employeeId'])
        assert_manages(user, q['employeeId'], 'attendance')
        qs = qs.filter(employee_id=q['employeeId'])
    if scope == 'own':
        qs = qs.filter(employee_id=me) if me else qs.none()
    elif scope == 'team':
        qs = qs.filter(Q(manages(me, F('employee_id'))) | Q(employee_id=me)) if me else qs.none()
    days = []
    for r in (_with_employee(qs).order_by('-local_date', 'employee__emp_code')
              .values('employee_id', 'emp_code', 'name_en', 'local_date', 'bs_date', 'status', 'flags', 'ot')[:500]):
        raw = next((f.get('rawMinutes') for f in r['flags'] or () if f.get('kind') == 'OTPreapprovalMissing'), None)
        days.append({'employee_id': str(r['employee_id']), 'emp_code': r['emp_code'], 'name_en': r['name_en'],
                     'local_date': r['local_date'].isoformat(), 'bs_date': r['bs_date'], 'status': r['status'],
                     'raw_min': _number(raw or 0), 'day_type': (r['ot'] or {}).get('dayType') or 'working'})
    return {'days': days}


# ---------------------------------------------------------------- slips (detected by the attendance engine)

# Regular pay runs that have already read the approved overtime of their period.
RUN_COUNTED = (PayrollRun.Status.COMPUTED, PayrollRun.Status.REVIEWED, PayrollRun.Status.APPROVED,
               PayrollRun.Status.LOCKED, PayrollRun.Status.DISBURSED, PayrollRun.Status.FILED)
RUN_CLOSED = (PayrollRun.Status.LOCKED, PayrollRun.Status.DISBURSED, PayrollRun.Status.FILED)


def _runs_covering(company_id, local_date):
    """Regular pay runs of the company's payroll period that holds the date, once they have been calculated."""
    return PayrollRun.objects.filter(company_id=company_id, run_type=PayrollRun.RunType.REGULAR, status__in=RUN_COUNTED,
                                     period__start_ad__lte=local_date, period__end_ad__gte=local_date)


def _run_state(status: str | None) -> str | None:
    if status is None:
        return None
    return 'locked' if status in RUN_CLOSED else 'computed'


def late_pay_note(company_id: str, local_date) -> dict:
    """{'nextRun': True, 'message'} when the pay run of the day's period is already calculated or locked: the decision
    still counts and payroll pays the overtime in the next pay run (the payroll agent's late-overtime path). {} else."""
    run = (_runs_covering(company_id, local_date).order_by('-created_at')
           .values('status', 'period__bs_year', 'period__bs_month').first())
    if not run:
        return {}
    month = bs_month_name(run['period__bs_year'], run['period__bs_month'])
    state = 'locked' if run['status'] in RUN_CLOSED else 'already calculated'
    return {'nextRun': True,
            'message': f'The {month} pay run is {state}, so this overtime will be paid in the next pay run.'}


def slips_queryset(user: AuthUser, query: dict):
    """The slips GET /ot/slips may show this user (HR all, a manager their team and themselves, an employee their
    own), newest day first, as a values() queryset. Each row carries the day's pre-approval (the approved request, else
    the pending one) and the state of the pay run of its period."""
    q = plain(validate(OtSlipsQueryIn, query))
    reviewer = has_role(user, *SLIP_REVIEWERS)
    if not reviewer:
        if not user.employee_id:
            raise ForbiddenError('no employee linked to this user')
        q['employeeId'] = user.employee_id         # an employee's own filter is ignored: always themselves
    cid = company_id_of(user)
    if q.get('employeeId'):
        _assert_in_company(cid, q['employeeId'])
    qs = OtSlipFilter(q, queryset=OtSlip.objects.for_company(cid)).qs
    if not has_module(user, 'attendance'):
        me = user.employee_id
        qs = qs.filter(Q(manages(me, F('employee_id'))) | Q(employee_id=me)) if me else qs.none()
    day_request = (OtRequest.objects.filter(employee_id=OuterRef('employee_id'), local_date=OuterRef('local_date'),
                                            status__in=OPEN_REQUEST)
                   .order_by(Case(When(status=ReqStatus.APPROVED, then=0), default=1), '-created_at'))
    run_status = Subquery(_runs_covering(OuterRef('employee__company_id'), OuterRef('local_date'))
                          .order_by('-created_at').values('status')[:1])
    return (_with_employee(qs)
            .annotate(request_id=Subquery(day_request.values('id')[:1]),
                      request_status=Subquery(day_request.values('status')[:1]),
                      preapproved_min=Subquery(day_request.filter(status=ReqStatus.APPROVED).values('approved_min')[:1]),
                      pay_run_status=run_status)
            .order_by('-local_date', '-id').values(*SLIP_FIELDS, *SLIP_LINKS))


def list_slips(user: AuthUser, query: dict) -> list[dict]:
    """GET /ot/slips -> the rows of {'slips'}. `pay_run` is 'computed' or 'locked' once the pay run of the slip's
    period has read its overtime (a decision then reaches pay in the next run), else null."""
    rows = list(slips_queryset(user, query)[:1000])
    for r in rows:
        r['pay_run'] = _run_state(r.pop('pay_run_status'))
    return rows


def slip_for(user: AuthUser, slip_id: str, *, lock: bool = False, expected: str | None = None) -> OtSlip:
    """A slip this user may decide: same company, not their own, someone they manage, not posted or converted. With
    `lock`, the row is locked for the decision's transaction, so two decisions on one slip run one after the
    other; with `expected` (the status the decider saw), a slip someone else decided meanwhile is a 409."""
    qs = OtSlip.objects.select_for_update(of=('self',)) if lock else OtSlip.objects
    s = get_or_404(qs, company_id_of(user), 'OT slip not found', pk=slip_id)
    if user.employee_id == str(s.employee_id):
        raise ForbiddenError('cannot decide your own overtime')
    assert_manages(user, str(s.employee_id), 'attendance')
    if s.status == SlipStatus.POSTED:
        raise ConflictError('slip already posted to payroll')
    if s.status == SlipStatus.COMP_OFF:
        raise ConflictError('slip already converted to substitute leave; the credit cannot be reversed here')
    if expected and s.status != expected:
        raise ConflictError(f'someone else already decided this overtime (it is now {s.status}); reload to see it')
    return s


def _credit_substitute(s: OtSlip, minutes, actor_id: str) -> tuple[float, str, str]:
    """Substitute leave for a slip's minutes under the existing comp-off rule (8 h a day, rounded half up to 0.01 day,
    to be used within 21 days of the day worked). Returns (days, expires_on, ledger_id)."""
    days = comp_off_days(minutes)
    expires = (s.local_date + timedelta(days=21)).isoformat()
    try:
        ledger_id = credit_comp_off(str(s.employee_id), days, expires, ref_type='ot_slip', ref_id=str(s.pk),
                                    note=f'comp-off for {minutes} min OT on {s.local_date.isoformat()}', posted_by=actor_id)
    except NotFoundError as e:
        if 'SUBSTITUTE' not in e.message:
            raise
        raise ConflictError('Holiday work earns substitute leave here, but the company has no Substitute leave type (code '
                            'SUBSTITUTE). Add it under Leave types, or change "Work on a public holiday" in the '
                            'attendance settings.') from None
    return days, expires, ledger_id


def _tell_substitute(company_id: str, s: OtSlip, days: float, expires: str) -> None:
    employee_id = str(s.employee_id)
    notify(company_id=company_id, user_id=user_id_for_employee(employee_id), employee_id=employee_id,
           template='ot.substitute_leave', title='Substitute leave credited',
           body=f'{_number(days)} day(s) of substitute leave for your work on {bs_label(s.local_date)}. '
                f'Use it by {bs_label(date.fromisoformat(expires))}.',
           payload={'slipId': str(s.pk)}, channels=['push'])


def _approve(user: AuthUser, sid, b: dict, cap, holiday_work: str = 'pay') -> tuple[int, OtSlip, dict | None]:
    """Approve a slip. Work on a public holiday under the 'substitute leave' holiday-work setting is approved as
    substitute leave instead of pay (credited to the ledger at once); everything else is approved for
    payroll. Returns (approved minutes, slip, {'days', 'expiresOn'} or None)."""
    s = slip_for(user, sid, lock=True, expected=b.get('expectedStatus'))
    if s.status not in (SlipStatus.DETECTED, SlipStatus.REJECTED):
        raise ConflictError(f'slip is already {s.status}')
    asked = b.get('approvedMin')
    approved = _number(min(s.detected_min if asked is None else asked, s.detected_min, cap))
    if holiday_work == 'substitute_leave' and s.day_type == 'holiday' and approved > 0:
        days, expires, ledger_id = _credit_substitute(s, approved, user.id)
        OtSlip.objects.filter(pk=sid).update(status=SlipStatus.COMP_OFF, approved_min=approved, comp_off_ledger_id=ledger_id,
                                             reviewed_by_id=user.id, reviewed_at=Now())
        audit('approve', 'ot_slip', actor_id=user.id, row_id=sid,
              after={'approvedMin': approved, 'substituteLeave': {'days': _number(days), 'expires': expires}})
        _tell_substitute(company_id_of(user), s, days, expires)
        return approved, s, {'days': _number(days), 'expiresOn': expires}
    OtSlip.objects.filter(pk=sid).update(status=SlipStatus.APPROVED, approved_min=approved, reviewed_by_id=user.id,
                                         reviewed_at=Now())
    audit('approve', 'ot_slip', actor_id=user.id, row_id=sid, after={'approvedMin': approved})
    return approved, s, None


def _approved_answer(company_id: str, approved, s: OtSlip, substitute: dict | None) -> dict:
    if substitute:
        return {'approvedMin': approved, 'substituteLeave': substitute}
    return {'approvedMin': approved, **late_pay_note(company_id, s.local_date)}


def approve_slip(user: AuthUser, slip_id: str, body: dict | None = None) -> dict:
    """POST /ot/slips/:id/approve {approvedMin?, expectedStatus?} -> {'ok', 'approvedMin'}, capped at the detected
    minutes and the company's daily cap. When the period's pay run is already calculated or locked the approval still
    counts, and the answer adds {'nextRun': True, 'message'}: payroll pays it in the next run."""
    _require_role(user, *SLIP_REVIEWERS)
    sid = parse_uuid(slip_id)
    b = validate(OtApproveSlipIn, body or {})
    cid = company_id_of(user)
    policy = ot_policy(cid)
    with transaction.atomic():
        approved, s, substitute = _approve(user, sid, b, policy['capDayMin'], policy['holidayWork'])
    return {'ok': True, **_approved_answer(cid, approved, s, substitute)}


def bulk_approve_slips(user: AuthUser, body: dict) -> dict:
    """POST /ot/slips/bulk-approve {ids, expectedStatus?} -> {'results': [{'id', 'approvedMin'} | {'id', 'error'}]}:
    each slip is approved at its detected minutes (within the daily cap) or refused on its own; nobody approves their
    own overtime, and a repeated id counts once."""
    _require_role(user, *SLIP_REVIEWERS)
    b = plain(validate(OtBulkApproveSlipsIn, body))
    cid = company_id_of(user)
    policy = ot_policy(cid)
    results = []
    for sid in dict.fromkeys(b['ids']):
        try:
            with transaction.atomic():
                approved, s, substitute = _approve(user, sid, {'expectedStatus': b.get('expectedStatus')},
                                                   policy['capDayMin'], policy['holidayWork'])
        except (ConflictError, ForbiddenError, NotFoundError) as e:
            results.append({'id': sid, 'error': e.message})
            continue
        results.append({'id': sid, **_approved_answer(cid, approved, s, substitute)})
    return {'results': results}


def reject_slip(user: AuthUser, slip_id: str, body: dict | None) -> dict:
    """POST /ot/slips/:id/reject {reason, expectedStatus?} -> {'ok'}."""
    _require_role(user, *SLIP_REVIEWERS)
    sid = parse_uuid(slip_id)
    b = validate(OtRejectSlipIn, body)
    with transaction.atomic():
        s = slip_for(user, sid, lock=True, expected=b.get('expectedStatus'))
        if s.status not in (SlipStatus.DETECTED, SlipStatus.APPROVED):
            raise ConflictError(f'slip is already {s.status}')
        OtSlip.objects.filter(pk=sid).update(status=SlipStatus.REJECTED, approved_min=0, reviewed_by_id=user.id,
                                             reviewed_at=Now())
        audit('reject', 'ot_slip', actor_id=user.id, row_id=sid, after={'reason': b['reason'], 'employeeId': str(s.employee_id)})
    return {'ok': True}


def comp_off_days(minutes: int) -> float:
    """Substitute leave for overtime minutes: a working day is 8 h, rounded half up to 0.01 day."""
    return float((Decimal(minutes) / 480).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def comp_off_slip(user: AuthUser, slip_id: str, body: dict | None = None) -> dict:
    """POST /ot/slips/:id/comp-off {expectedStatus?} -> {'ok', 'days', 'expiresOn'}: substitute leave instead of pay
    (Sec 42: used within 21 days)."""
    _require_role(user, *SLIP_REVIEWERS)
    sid = parse_uuid(slip_id)
    b = validate(OtCompOffIn, body or {})
    with transaction.atomic():
        # The row lock makes a concurrent approval and conversion run one after the other: the second sees the first's
        # result (and, with expectedStatus, is refused), so a double click cannot credit substitute leave twice either.
        s = slip_for(user, sid, lock=True, expected=b.get('expectedStatus'))
        if s.status == SlipStatus.REJECTED:
            raise ConflictError('slip was already converted, posted or rejected')
        minutes = s.detected_min if s.approved_min is None else s.approved_min
        days, expires, ledger_id = _credit_substitute(s, minutes, user.id)
        OtSlip.objects.filter(pk=sid).update(status=SlipStatus.COMP_OFF, approved_min=minutes, comp_off_ledger_id=ledger_id,
                                             reviewed_by_id=user.id, reviewed_at=Now())
        audit('comp_off', 'ot_slip', actor_id=user.id, row_id=sid, after={'days': _number(days), 'expires': expires})
    return {'ok': True, 'days': _number(days), 'expiresOn': expires}


def choose_substitute_leave(user: AuthUser, slip_id: str) -> dict:
    """POST /ot/slips/:id/substitute-leave -> {'ok', 'days', 'expiresOn'}: under the "employee's choice" holiday-work
    setting, employees take substitute leave instead of pay for their own approved work on a public holiday, until
    the pay run of that period is calculated (after that it is paid, and HR can still give comp-off)."""
    if not user.employee_id:
        raise ForbiddenError('no employee linked to this user')
    sid = parse_uuid(slip_id)
    cid = company_id_of(user)
    if ot_policy(cid)['holidayWork'] != 'employee_choice':
        raise ConflictError('Your company decides how work on a public holiday is compensated, so there is nothing to '
                            'choose.')
    with transaction.atomic():
        s = get_or_404(OtSlip.objects.select_for_update(of=('self',)), cid, 'OT slip not found', pk=sid)
        if str(s.employee_id) != str(user.employee_id):
            raise NotFoundError('OT slip not found')
        if s.day_type != 'holiday':
            raise ConflictError('Only work on a public holiday can be taken as substitute leave.')
        if s.status != SlipStatus.APPROVED or not s.approved_min:
            raise ConflictError(f'Only approved holiday overtime can be taken as substitute leave (this one is {s.status}).')
        if late_pay_note(cid, s.local_date):
            raise ConflictError('The pay run for this day is already calculated, so this overtime is paid. Ask HR if '
                                'you want substitute leave instead.')
        days, expires, ledger_id = _credit_substitute(s, s.approved_min, user.id)
        # The manager's approval (reviewed_by/at) stays on the slip; the choice is the employee's, and audited as such.
        OtSlip.objects.filter(pk=sid).update(status=SlipStatus.COMP_OFF, comp_off_ledger_id=ledger_id)
        audit('comp_off', 'ot_slip', actor_id=user.id, row_id=str(sid),
              after={'days': _number(days), 'expires': expires, 'choice': 'employee'})
    return {'ok': True, 'days': _number(days), 'expiresOn': expires}


# ---------------------------------------------------------------- inspector-ready register

def register(user: AuthUser, query: dict) -> tuple[str, list[dict]]:
    """GET /ot/register -> (format, rows). Every slip in the range (of one status with `status`) with the BS date of
    its attendance day."""
    _require_role(user, *MODULE_ROLES['attendance'])
    q = validate(OtRegisterQueryIn, query)
    bs_date = Subquery(_latest_days().filter(employee=OuterRef('employee'), local_date=OuterRef('local_date'))
                       .values('bs_date')[:1])
    qs = _with_employee(OtSlip.objects.for_company(company_id_of(user))).filter(local_date__range=(q['from'], q['to']))
    if q.get('status'):
        # The export follows the list's status filter.
        qs = qs.filter(status=q['status'])
    data = list(qs.annotate(bs_date=bs_date).order_by('local_date', 'employee__emp_code').values(*REGISTER_COLUMNS))
    return q['format'], data


def register_csv(data: list[dict]) -> str:
    """The register as the TS wrote it: BOM, header row, CRLF line ends, formula-safe cells."""
    from hajiri.web.csv import to_csv
    return to_csv([{'key': c, 'header': c} for c in REGISTER_COLUMNS], data)
