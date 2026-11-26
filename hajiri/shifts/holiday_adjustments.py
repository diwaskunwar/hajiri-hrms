"""
Holiday changes that reach locked payroll (BRIEF section 13: locked payroll, approved records
and punches are never rewritten).

A holiday change recomputes everyone employed on its days (holidays.holiday_changed). Two kinds of record do not follow:

- a day payroll has locked (attendance_day.locked_at): the recompute leaves it as it is (attendance/service.py);
- overtime already approved, paid (posted) or turned into compensatory leave: a recompute never overwrites the slip.

When the change would alter such a record in a way that matters for pay, the recompute calls this module, which keeps
one open item per employee, day and kind (holiday_adjustment) with the record as payroll has it (`before`), what it
would be now (`after`) and the effect in words. Nothing else changes. HR or a payroll admin then settles the item
through a payroll run that is still open, as an ARREARS one-time input (the
locked payslip stays, a later run pays or recovers the difference), or dismisses it with a reason. If a later change
puts the day back as payroll has it, the open item closes by itself (resolution `undone`). After each drain of the
recompute queue, HR and payroll admins of each company with new items get one notification.

What matters for pay: a status that changes to or from Holiday, except between Holiday and WeeklyOff on a day without
work (both are paid days off), and overtime whose day type changes to or from holiday. Items are made by the system
and carry their own history (created_at, updated_at, resolution); the people who settle or dismiss them are audited.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Count
from django.db.models.functions import Now

from hajiri.core.audit import audit
from hajiri.core.auth import MODULE_ROLES, AuthUser, has_role
from hajiri.core.errors import ConflictError, ForbiddenError, NotFoundError
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.db.models import AttendanceDay, Employee, HolidayAdjustment, OtSlip, PayrollPeriod, PayrollRun, Payslip

Kind, Status = HolidayAdjustment.Kind, HolidayAdjustment.Status
SETTLED_SLIPS = (OtSlip.Status.APPROVED, OtSlip.Status.POSTED, OtSlip.Status.COMP_OFF)
LOCKED_RUNS = (PayrollRun.Status.LOCKED, PayrollRun.Status.DISBURSED, PayrollRun.Status.FILED)
PAYING_RUNS = (PayrollRun.RunType.REGULAR, PayrollRun.RunType.FINAL_SETTLEMENT)
OFF_DAYS = {'Holiday', 'WeeklyOff'}
UNDONE = 'A later change put the day back as payroll has it.'
TEMPLATE = 'holiday.adjustments'
LABELS = dict(AttendanceDay.Status.choices)
ITEM_FIELDS = ('id', 'employee_id', 'local_date', 'kind', 'reason', 'status', 'before', 'after', 'effect', 'resolution',
               'resolved_at', 'resolved_by_id', 'attendance_day_id', 'ot_slip_id', 'paid_by_run_id', 'notified_at',
               'created_at', 'updated_at')


# ---------------------------------------------------------------- what payroll has, what it would be

def _lop(v: dict) -> Decimal | None:
    """Days of loss of pay of a day, as payroll counts them (payroll/runs.py LOSS_OF_PAY; a test keeps the two equal).
    None for Unscheduled: the company's payroll policy decides."""
    kinds = {f.get('kind') for f in v.get('flags') or () if isinstance(f, dict)}
    s = v.get('status')
    if s == AttendanceDay.Status.UNSCHEDULED:
        return None
    if s == AttendanceDay.Status.ABSENT:
        return Decimal('1') if 'HalfDayLeave' not in kinds or 'UnpaidLeave' in kinds else Decimal('0.5')
    if s == AttendanceDay.Status.HALF_DAY:
        return Decimal('0.5')
    if s == AttendanceDay.Status.ON_LEAVE and 'UnpaidLeave' in kinds:
        return Decimal('1')
    if s == AttendanceDay.Status.HALF_DAY_LEAVE and 'UnpaidLeave' in kinds:
        return Decimal('0.5')
    return Decimal('0')


def _ot(ot: dict | None) -> tuple[int, str | None, str | None]:
    ot = ot if isinstance(ot, dict) else {}
    m = ot.get('multiplier')
    return int(ot.get('minutes') or 0), ot.get('day_type') or ot.get('dayType'), (str(m) if m is not None else None)


def day_view(status: str, worked_min, ot: dict | None, flags) -> dict:
    minutes, day_type, mult = _ot(ot)
    v = {'status': status, 'workedMin': int(worked_min or 0), 'otMin': minutes, 'otDayType': day_type, 'multiplier': mult,
         'flags': [f for f in (flags or []) if isinstance(f, dict) and f.get('kind') in ('HalfDayLeave', 'UnpaidLeave', 'HolidayWork')]}
    lop = _lop(v)
    v['lopDays'] = None if lop is None else str(lop)
    return v


def _day_matters(b: dict, a: dict) -> bool:
    if 'Holiday' not in (b['status'], a['status']) and 'holiday' not in (b['otDayType'], a['otDayType']):
        return False
    if b['status'] != a['status']:
        worked = b['workedMin'] or a['workedMin'] or b['otMin'] or a['otMin']
        if worked or not {b['status'], a['status']} <= OFF_DAYS:
            return True
    return bool(b['otMin'] or a['otMin']) and (b['otDayType'], b['multiplier']) != (a['otDayType'], a['multiplier'])


def _ot_text(minutes: int, day_type: str | None, mult: str | None) -> str:
    if not minutes:
        return 'no overtime'
    return f"{minutes} min of {(day_type or 'working').replace('_', ' ')}-day overtime" + (f' at {mult}x' if mult else '')


def _effect(kind: str, b: dict, a: dict) -> str:
    if kind == Kind.OT_SLIP:
        return (f"Overtime {b['slipStatus']}: {_ot_text(b['otMin'], b['otDayType'], b['multiplier'])}; the day would now give "
                f"{_ot_text(a['otMin'], a['otDayType'], a['multiplier'])}. The slip is unchanged.")
    parts = []
    if b['status'] != a['status']:
        lop = '' if b['lopDays'] == a['lopDays'] else (
            f" (loss of pay {b['lopDays'] if b['lopDays'] is not None else 'per payroll policy'} -> "
            f"{a['lopDays'] if a['lopDays'] is not None else 'per payroll policy'} day)")
        parts.append(f"Locked as {LABELS.get(b['status'], b['status'])}; would now be {LABELS.get(a['status'], a['status'])}{lop}")
    if (b['otMin'] or a['otMin']) and (b['otDayType'], b['multiplier'], b['otMin']) != (a['otDayType'], a['multiplier'], a['otMin']):
        parts.append(f"overtime: {_ot_text(b['otMin'], b['otDayType'], b['multiplier'])} -> "
                     f"{_ot_text(a['otMin'], a['otDayType'], a['multiplier'])}")
    return '; '.join(parts) + '. The locked day is unchanged.'


def _reason(company_id: str, employee_id: str, local_date: str, holiday_now: bool) -> str:
    if not holiday_now:
        return 'No holiday applies to the employee on this day any more.'
    from .holiday_rules import holiday_map
    found = holiday_map(company_id, None, local_date, local_date, employee_ids=[employee_id])
    names = [r['name_en'] for rows in found.values() for r in rows if r['applies']]
    return f"Holiday now applies: {', '.join(dict.fromkeys(names))}." if names else 'A holiday now applies on this day.'


def _record(company_id: str, employee_id: str, local_date: str, kind: str, before: dict, after: dict, matters: bool,
            holiday_now: bool, **links) -> None:
    """Open, update or close the item of one employee, day and kind. Called under the recompute's advisory lock on the
    day, so two recomputes of one day never race here."""
    open_ = HolidayAdjustment.objects.for_company(company_id).filter(employee_id=employee_id, local_date=local_date, kind=kind,
                                                                     status=Status.OPEN)
    current = open_.values('id', 'before', 'after').first()
    if not matters:
        if current:
            open_.update(status=Status.DISMISSED, resolution={'by': 'undone', 'reason': UNDONE}, resolved_at=Now(),
                         updated_at=Now())
        return
    fields = {'before': before, 'after': after, 'effect': _effect(kind, before, after),
              'reason': _reason(company_id, employee_id, local_date, holiday_now), **links}
    if current:
        if (current['before'], current['after']) != (before, after):
            open_.update(updated_at=Now(), **fields)
        return
    HolidayAdjustment.objects.create(company_id=company_id, employee_id=employee_id, local_date=local_date, kind=kind, **fields)


def locked_day(company_id: str, employee_id: str, local_date: str, day) -> None:
    """A recompute found the day locked by payroll (attendance/service.py): compare what is locked with `day`."""
    stored = (AttendanceDay.objects.for_company(company_id).filter(employee_id=employee_id, local_date=local_date).order_by('-version')
              .values('id', 'status', 'worked_min', 'ot', 'flags').first())
    if not stored:
        return
    before = day_view(stored['status'], stored['worked_min'], stored['ot'], stored['flags'])
    after = day_view(day.status, day.worked_min, day.ot.to_dict(), [f.to_dict() for f in day.flags])
    slip = (OtSlip.objects.for_company(company_id).filter(employee_id=employee_id, local_date=local_date, status__in=SETTLED_SLIPS)
            .values_list('id', flat=True).first())
    _record(company_id, employee_id, local_date, Kind.LOCKED_DAY, before, after, _day_matters(before, after),
            day.status == 'Holiday' or day.ot.day_type == 'holiday', attendance_day_id=stored['id'], ot_slip_id=slip)


def settled_slip(company_id: str, employee_id: str, local_date: str, attendance_day_id, day) -> None:
    """After a recompute of an unlocked day: an approved, paid or comp-off slip keeps the day type it was approved
    with; if a holiday change moved the day to or from holiday, that becomes an item."""
    slip = (OtSlip.objects.for_company(company_id).filter(employee_id=employee_id, local_date=local_date, status__in=SETTLED_SLIPS)
            .values('id', 'status', 'day_type', 'multiplier', 'approved_min', 'detected_min').first())
    if not slip:
        return
    before = {'slipStatus': slip['status'], 'otMin': int(slip['approved_min'] if slip['approved_min'] is not None else slip['detected_min']),
              'otDayType': slip['day_type'], 'multiplier': str(slip['multiplier'])}
    minutes, day_type, mult = _ot(day.ot.to_dict())
    after = {'status': day.status, 'otMin': minutes, 'otDayType': day_type, 'multiplier': mult}
    matters = 'holiday' in (before['otDayType'], day_type) and before['otDayType'] != day_type
    _record(company_id, employee_id, local_date, Kind.OT_SLIP, before, after, matters, day_type == 'holiday',
            attendance_day_id=attendance_day_id, ot_slip_id=slip['id'])


def notify_pending() -> int:
    """One notification per company with items not yet announced, to its HR and payroll admins. Returns the items
    announced. Rows another worker is announcing are skipped."""
    from hajiri.notifications.service import notify, user_ids_with_role
    with transaction.atomic():
        # Install-wide system job on purpose: it announces every company's new items, each to that company's own users.
        rows = list(HolidayAdjustment.objects.select_for_update(skip_locked=True)
                    .filter(status=Status.OPEN, notified_at__isnull=True).values_list('id', 'company_id'))
        if not rows:
            return 0
        by_company: dict[str, int] = {}
        for _id, cid in rows:
            by_company[str(cid)] = by_company.get(str(cid), 0) + 1
        for cid, n in by_company.items():
            users = dict.fromkeys([*user_ids_with_role(cid, 'hr'), *user_ids_with_role(cid, 'payroll_admin')])
            things = 'record' if n == 1 else 'records'
            for uid in users:
                notify(company_id=cid, user_id=uid, template=TEMPLATE,
                       title=f'Holiday changes reach {n} locked payroll {things}',
                       body=(f'{n} attendance {"day" if n == 1 else "days"} or overtime {things} that payroll has locked or '
                             'approved would change with recent holiday changes. Nothing was rewritten. Review them in '
                             'Settings, Public holidays: settle each through a payroll run or dismiss it.'),
                       payload={'count': n})
        # Install-wide on purpose: exactly the rows locked above.
        HolidayAdjustment.objects.filter(pk__in=[i for i, _c in rows]).update(notified_at=Now())
    return len(rows)


# ---------------------------------------------------------------- HR and payroll

def _require_view(user: AuthUser) -> None:
    roles = (*MODULE_ROLES['attendance'], *MODULE_ROLES['payroll'])
    if not has_role(user, *roles):
        raise ForbiddenError(f"requires role {' or '.join(dict.fromkeys(roles))}")


def _require_payroll(user: AuthUser) -> None:
    if not has_role(user, *MODULE_ROLES['payroll']):
        raise ForbiddenError(f"requires role {' or '.join(MODULE_ROLES['payroll'])}")


def _locked_runs(company_id: str, items: list[dict]) -> dict[tuple[str, str], dict]:
    """{(employee_id, day): the locked regular or final settlement payslip that paid the day}, in three queries."""
    if not items:
        return {}
    days = [i['local_date'] for i in items]
    periods = list(PayrollPeriod.objects.for_company(company_id).filter(start_ad__lte=max(days), end_ad__gte=min(days))
                   .values('id', 'bs_year', 'bs_month', 'start_ad', 'end_ad'))
    if not periods:
        return {}
    runs = {str(r['id']): r for r in PayrollRun.objects.for_company(company_id).filter(
        period_id__in=[p['id'] for p in periods], run_type__in=PAYING_RUNS, status__in=LOCKED_RUNS)
        .values('id', 'period_id', 'run_type', 'status', 'locked_at')}
    slips = {}
    for s in (Payslip.objects.for_company(company_id).filter(run_id__in=list(runs), employee_id__in={i['employee_id'] for i in items})
              .values('id', 'run_id', 'employee_id', 'paid_days', 'lop_days', 'bs_days_in_month')):
        slips.setdefault(str(s['employee_id']), []).append(s)
    by_period = {str(p['id']): p for p in periods}
    out = {}
    for i in items:
        for s in slips.get(str(i['employee_id']), ()):
            r = runs[str(s['run_id'])]
            p = by_period[str(r['period_id'])]
            if p['start_ad'] <= i['local_date'] <= p['end_ad']:
                out[(str(i['employee_id']), i['local_date'].isoformat())] = {
                    'runId': str(r['id']), 'runType': r['run_type'], 'runStatus': r['status'], 'payslipId': str(s['id']),
                    'bsYear': p['bs_year'], 'bsMonth': p['bs_month'], 'paidDays': str(s['paid_days']),
                    'lopDays': str(s['lop_days']), 'daysInMonth': s['bs_days_in_month']}
    return out


def list_adjustments(user: AuthUser, query: dict) -> dict:
    """GET /shifts/holiday-adjustments: the items (open by default), with the locked payslip that paid each day."""
    from .serializers import AdjustmentQueryIn
    _require_view(user)
    q = plain(validate(AdjustmentQueryIn, query))
    cid = user.company_id
    qs = HolidayAdjustment.objects.for_company(cid)
    counts = dict(qs.values_list('status').annotate(n=Count('id')).order_by())
    if q.get('status', 'open') != 'all':
        qs = qs.filter(status=q.get('status', 'open'))
    if q.get('from'):
        qs = qs.filter(local_date__gte=q['from'])
    if q.get('to'):
        qs = qs.filter(local_date__lte=q['to'])
    if q.get('employeeId'):
        qs = qs.filter(employee_id=q['employeeId'])
    total = qs.count()
    items = list(qs.order_by('local_date', 'employee__emp_code', 'kind')
                 .values(*ITEM_FIELDS, 'employee__emp_code', 'employee__name_en')[:q.get('limit', 200)])
    paid = _locked_runs(cid, items)
    for i in items:
        i['empCode'], i['nameEn'] = i.pop('employee__emp_code'), i.pop('employee__name_en')
        i['lockedPayslip'] = paid.get((str(i['employee_id']), i['local_date'].isoformat()))
    return {'adjustments': items, 'total': total,
            'counts': {s: counts.get(s, 0) for s in Status.values}}


def _open_item(user: AuthUser, id_: str) -> dict:
    row = (HolidayAdjustment.objects.for_company(user.company_id).filter(pk=parse_uuid(id_))
           .values(*ITEM_FIELDS).first())
    if not row:
        raise NotFoundError('holiday adjustment not found')
    if row['status'] != Status.OPEN:
        raise ConflictError(f"this adjustment is already {row['status']}")
    return row


def dismiss(user: AuthUser, id_: str, body: dict) -> dict:
    """POST /shifts/holiday-adjustments/<id>/dismiss {reason}: no pay change for it (the reason is kept)."""
    from .serializers import AdjustmentDismissIn
    _require_payroll(user)
    b = plain(validate(AdjustmentDismissIn, body))
    with transaction.atomic():
        row = _open_item(user, id_)
        res = {'by': 'dismissed', 'reason': b['reason']}
        HolidayAdjustment.objects.for_company(user.company_id).filter(pk=row['id'], status=Status.OPEN).update(
            status=Status.DISMISSED, resolution=res, resolved_at=Now(), resolved_by_id=user.id, updated_at=Now())
        audit('dismiss', 'holiday_adjustment', actor_id=user.id, row_id=row['id'], before={'status': row['status']},
              after={'status': Status.DISMISSED, **res})
    return {'ok': True, 'id': row['id'], 'status': Status.DISMISSED}


def settle(user: AuthUser, id_: str, body: dict) -> dict:
    """POST /shifts/holiday-adjustments/<id>/settle {runId, amount, note?}: adds the difference to a payroll run that is
    still open as an ARREARS one-time input (payroll's own checks apply: run status, amount, not your own pay), and
    marks the item settled. The amount may be negative (a recovery). The locked payslip is not touched."""
    from hajiri.payroll import services as payroll
    from hajiri.payroll.runs import get_period, get_run
    from .serializers import AdjustmentSettleIn
    _require_payroll(user)
    b = plain(validate(AdjustmentSettleIn, body))
    with transaction.atomic():
        row = _open_item(user, id_)
        run = get_run(user.company_id, b['runId'])
        p = get_period(user.company_id, run['period_id'])
        emp = Employee.objects.for_company(user.company_id).filter(pk=row['employee_id']).values('join_date', 'exit_date').first()
        start, end = date.fromisoformat(str(p['start_ad'])), date.fromisoformat(str(p['end_ad']))
        if (emp['join_date'] and emp['join_date'] > end) or (emp['exit_date'] and emp['exit_date'] < start):
            raise ConflictError('the employee is not employed in that run\'s period, so the input would not be paid; '
                                'choose a run of a period they were employed in, or their final settlement')
        day = row['local_date'].isoformat()
        note = (b.get('note') or f"Holiday adjustment {day}: {row['effect']}")[:200]
        payroll.add_inputs(user, b['runId'], {'inputs': [{'employeeId': str(row['employee_id']), 'componentCode': 'ARREARS',
                                                          'amount': b['amount'], 'note': note}]})
        res = {'by': 'arrears', 'runId': str(run['id']), 'componentCode': 'ARREARS', 'amount': b['amount'], 'note': note}
        HolidayAdjustment.objects.for_company(user.company_id).filter(pk=row['id'], status=Status.OPEN).update(
            status=Status.ARREARS, paid_by_run_id=run['id'], resolution=res, resolved_at=Now(), resolved_by_id=user.id,
            updated_at=Now())
        audit('settle', 'holiday_adjustment', actor_id=user.id, row_id=row['id'], before={'status': row['status']},
              after={'status': Status.ARREARS, **res})
    return {'ok': True, 'id': row['id'], 'status': Status.ARREARS, 'runId': str(run['id'])}
