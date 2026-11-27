"""
Per-person settings HR can change on an employee's profile, over the company's defaults.

* Attendance rules: grace for coming late and leaving early, how early or late punches still count, the minutes for a
  half day or an absence, and break minutes. Each starts as the person's shift (the company default); HR changes only
  what differs for this person. The person's open (not locked) days of the last 45 days are worked out again.
* Contracts: the person's employment terms over time (probation, permanent, fixed-term and its renewals, part-time,
  casual, intern, consultant). The newest record sets the profile's probation end and contract end, and the status
  shown everywhere ("On probation", "Permanent", "Contract until ...", "Contract ended").
"""
from __future__ import annotations

from datetime import date, timedelta

from django.db import transaction
from django.db.models import F
from django.db.models.functions import Now

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, assert_not_self, company_id_of, has_role
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError, ForbiddenError, NotFoundError
from hajiri.db.models import Employee, EmployeeAttendanceRule, EmployeeContract, ShiftAssignment

RULES = {
    'graceInMin': ('grace_in_min', 'Minutes late before counted late'),
    'graceOutMin': ('grace_out_min', 'Minutes early before counted as leaving early'),
    'earlyInWindowMin': ('early_in_window_min', 'How early a punch-in still counts'),
    'lateOutWindowMin': ('late_out_window_min', 'How late a punch-out still counts'),
    'halfDayThresholdMin': ('half_day_threshold_min', 'Minutes worked below which the day is a half day'),
    'absentThresholdMin': ('absent_threshold_min', 'Minutes worked below which the day is absent'),
    'breakMinutes': ('break_minutes', 'Unpaid break minutes'),
}
RECOMPUTE_DAYS = 45


def _hr(user: AuthUser) -> str:
    if not has_role(user, 'hr', 'attendance_admin'):
        raise ForbiddenError('requires role hr or attendance admin')
    return company_id_of(user)


def _employee(company_id: str, employee_id: str) -> dict:
    e = Employee.objects.for_company(company_id).filter(pk=employee_id).values('id', 'name_en', 'probation_end', 'contract_end',
                                                                                 'confirmed_on', 'join_date', 'exit_date').first()
    if not e:
        raise NotFoundError('employee not found')
    return e


# ---------------------------------------------------------------- attendance rules

def attendance_rule(user: AuthUser, employee_id: str) -> dict:
    cid = _hr(user)
    _employee(cid, employee_id)
    today = npt_today()
    shift = (ShiftAssignment.objects.for_company(cid).filter(employee_id=employee_id, valid__contains=today)
             .values('shift__name_en', 'shift__code', *[f'shift__{c}' for c, _ in RULES.values()]).first())
    own = EmployeeAttendanceRule.objects.for_company(cid).filter(employee_id=employee_id).values(
        'note', 'updated_at', *[c for c, _ in RULES.values()]).first() or {}
    return {
        'shift': {'name': shift['shift__name_en'], 'code': shift['shift__code']} if shift else None,
        'rules': [{'key': k, 'label': label, 'company': shift[f'shift__{col}'] if shift else None, 'own': own.get(col)}
                  for k, (col, label) in RULES.items()],
        'note': own.get('note'), 'updatedAt': own['updated_at'].isoformat() if own.get('updated_at') else None,
    }


def save_attendance_rule(user: AuthUser, employee_id: str, body: dict) -> dict:
    cid = _hr(user)
    _employee(cid, employee_id)
    assert_not_self(user, employee_id, 'another HR user changes your own attendance rules')
    values = {}
    for k, (col, _) in RULES.items():
        v = body.get(k)
        if v is not None and (not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 720):
            raise BadRequestError(f'{RULES[k][1]}: a whole number of minutes from 0 to 720, or empty')
        values[col] = v
    note = (body.get('note') or '').strip()[:300] or None
    with transaction.atomic():
        if all(v is None for v in values.values()):
            EmployeeAttendanceRule.objects.for_company(cid).filter(employee_id=employee_id).delete()
        else:
            n = EmployeeAttendanceRule.objects.for_company(cid).filter(employee_id=employee_id).update(
                **values, note=note, updated_by_id=user.id, updated_at=Now())
            if not n:
                EmployeeAttendanceRule.objects.create(employee_id=employee_id, company_id=cid, note=note, updated_by_id=user.id, **values)
        audit('update', 'employee_attendance_rule', actor_id=user.id, row_id=employee_id,
              after={k: values[c] for k, (c, _) in RULES.items()})
    redone = _recompute_open_days(employee_id)
    return {**attendance_rule(user, employee_id), 'recalculatedDays': redone}


def _recompute_open_days(employee_id: str) -> int:
    from hajiri.attendance.service import is_attendance_locked, recompute_day
    today = npt_today()
    n = 0
    for i in range(RECOMPUTE_DAYS):
        d = (today - timedelta(days=i)).isoformat()
        if is_attendance_locked(employee_id, d):
            continue
        try:
            recompute_day(employee_id, d)
            n += 1
        except Exception:  # noqa: BLE001 - a day that cannot be worked out keeps its last result
            continue
    return n


# ---------------------------------------------------------------- contracts and status

def status_of(e: dict, latest: dict | None, today: date | None = None) -> dict:
    """The person's employment status in words, with the date that matters."""
    today = today or npt_today()
    if e.get('exit_date') and e['exit_date'] <= today:
        return {'key': 'left', 'label': 'Left', 'date': e['exit_date'].isoformat(), 'color': 'gray'}
    kind = latest['kind'] if latest else None
    end = (latest or {}).get('end_date') or e.get('contract_end')
    if kind == 'probation' or (not kind and e.get('probation_end') and not e.get('confirmed_on') and e['probation_end'] >= today):
        pe = (latest or {}).get('end_date') or e.get('probation_end')
        return {'key': 'probation', 'label': 'On probation', 'date': pe.isoformat() if pe else None, 'color': 'yellow'}
    if end and end < today:
        return {'key': 'contract_ended', 'label': 'Contract ended', 'date': end.isoformat(), 'color': 'red'}
    if end:
        soon = (end - today).days <= 30
        label = dict(EmployeeContract.Kind.choices).get(kind, 'Contract')
        return {'key': 'contract', 'label': f'{label} until', 'date': end.isoformat(), 'color': 'orange' if soon else 'blue'}
    if kind:
        return {'key': kind, 'label': dict(EmployeeContract.Kind.choices)[kind], 'date': None, 'color': 'green'}
    return {'key': 'permanent', 'label': 'Permanent', 'date': None, 'color': 'green'}


def contracts(user: AuthUser, employee_id: str) -> dict:
    cid = company_id_of(user)
    if not has_role(user, 'hr') and str(user.employee_id) != str(employee_id):
        raise ForbiddenError('requires role hr')
    e = _employee(cid, employee_id)
    rows = list(EmployeeContract.objects.for_company(cid).filter(employee_id=employee_id)
                .order_by('-start_date', '-created_at').values('id', 'kind', 'start_date', 'end_date', 'note', 'file_id',
                                                                created_by_name=F('created_by__name')))
    return {'status': status_of(e, rows[0] if rows else None),
            'kinds': [{'value': v, 'label': lbl} for v, lbl in EmployeeContract.Kind.choices],
            'contracts': [{'id': str(r['id']), 'kind': r['kind'], 'kindLabel': dict(EmployeeContract.Kind.choices)[r['kind']],
                           'startDate': r['start_date'].isoformat(), 'endDate': r['end_date'].isoformat() if r['end_date'] else None,
                           'note': r['note'], 'fileId': str(r['file_id']) if r['file_id'] else None, 'by': r['created_by_name']}
                          for r in rows]}


def _sync_profile(cid: str, employee_id: str) -> None:
    """The newest contract sets the profile's probation end and contract end."""
    latest = (EmployeeContract.objects.for_company(cid).filter(employee_id=employee_id)
              .order_by('-start_date', '-created_at').values('kind', 'end_date').first())
    if not latest:
        return
    sets = {'contract_end': latest['end_date'] if latest['kind'] != 'probation' else None}
    if latest['kind'] == 'probation':
        sets['probation_end'] = latest['end_date']
    Employee.objects.for_company(cid).filter(pk=employee_id).update(**sets, updated_at=Now())


def save_contract(user: AuthUser, employee_id: str, body: dict, contract_id: str | None = None) -> dict:
    from hajiri.files.store import attach_file
    if not has_role(user, 'hr'):
        raise ForbiddenError('requires role hr')
    cid = company_id_of(user)
    _employee(cid, employee_id)
    assert_not_self(user, employee_id, 'another HR user records your own contract')
    kind = body.get('kind')
    if kind not in EmployeeContract.Kind.values:
        raise BadRequestError('choose the kind of employment')
    try:
        start = date.fromisoformat(body.get('startDate') or '')
        end = date.fromisoformat(body['endDate']) if body.get('endDate') else None
    except ValueError as e:
        raise BadRequestError('dates are YYYY-MM-DD') from e
    if end and end < start:
        raise BadRequestError('the end date is before the start date')
    if kind in ('probation', 'fixed_term') and not end:
        raise BadRequestError('probation and fixed-term contracts need an end date')
    if kind == 'probation' and (end - start).days > 183:
        # Labour Act 2074 s.13: at most six months of probation (confirm with your adviser for special cases).
        raise BadRequestError('probation can be at most six months')
    fields = {'kind': kind, 'start_date': start, 'end_date': end, 'note': (body.get('note') or '').strip()[:500] or None,
              'file_id': body.get('fileId') or None}
    with transaction.atomic():
        if fields['file_id']:
            attach_file(company_id=cid, file_id=fields['file_id'], user_id=user.id, purpose=('employee_document', 'contract'),
                        attached_to=f'employee_contract:{employee_id}')
        if contract_id:
            if not EmployeeContract.objects.for_company(cid).filter(pk=contract_id, employee_id=employee_id).update(**fields):
                raise NotFoundError('contract not found')
            rid = contract_id
        else:
            rid = str(EmployeeContract.objects.create(company_id=cid, employee_id=employee_id, created_by_id=user.id, **fields).pk)
        _sync_profile(cid, employee_id)
        audit('update' if contract_id else 'create', 'employee_contract', actor_id=user.id, row_id=rid,
              after={'employeeId': str(employee_id), 'kind': kind, 'start': start.isoformat(), 'end': end and end.isoformat()})
    return contracts(user, employee_id)


def delete_contract(user: AuthUser, employee_id: str, contract_id: str) -> dict:
    if not has_role(user, 'hr'):
        raise ForbiddenError('requires role hr')
    cid = company_id_of(user)
    with transaction.atomic():
        n, _ = EmployeeContract.objects.for_company(cid).filter(pk=contract_id, employee_id=employee_id).delete()
        if not n:
            raise NotFoundError('contract not found')
        _sync_profile(cid, employee_id)
        audit('delete', 'employee_contract', actor_id=user.id, row_id=contract_id)
    return contracts(user, employee_id)


def contracts_ending(company_id: str, within_days: int = 30) -> list[dict]:
    """Fixed-term contracts and probations ending soon (for dashboards and the inbox)."""
    today = npt_today()
    soon = today + timedelta(days=within_days)
    out = []
    for e in (Employee.objects.for_company(company_id).filter(status=Employee.Status.ACTIVE, contract_end__range=(today, soon))
              .order_by('contract_end').values('id', 'name_en', 'contract_end')):
        out.append({'employeeId': str(e['id']), 'name': e['name_en'], 'date': e['contract_end'].isoformat(), 'what': 'contract ends'})
    return out
