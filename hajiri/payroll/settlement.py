"""
Final settlement rules (-2).

- One settlement per exit: while a settlement is open no other is created, and a locked one settles its exit for good
  (a cancelled run does not count; an employee rehired and leaving again gets a new settlement).
- A final settlement settles the payroll period that contains the exit date (the *settled period*), whichever period
  the run itself is created in. Settling a month later is the usual practice, so a run in the period after the exit
  month still pays the exit month.
- A settled leaver is left out of the regular run of the settled period; a regular run that included them before the
  settlement existed cannot be locked until it is calculated again.
- A leaver already paid for the settled period by a locked regular run gets no salary lines in the settlement (only
  the settlement items: leave encashment, festival allowance, notice pay, loans), so the same days are never paid twice.
- Leave encashed by a locked settlement is debited from the leave ledger, once per payslip and leave type.
- The dues are due within the days of the approved labour.final_settlement_days rule (Labour Act Sec 148: 15) after the
  exit: `dues_deadline` gives the date, shown to HR in pre-flight and on the leaver's exit; a late settlement is warned
  about, never blocked.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db.models import DecimalField, Sum, Value
from django.db.models.functions import Coalesce

from engines.bs_calendar import ad_to_bs

from hajiri.core.clock import npt_today
from hajiri.core.errors import ConflictError
from hajiri.db.models import Employee, LeaveLedger, PayrollRun, Payslip, PayslipLine

from .numbers import iso
from .rules import approved_value

RunType, RunStatus = PayrollRun.RunType, PayrollRun.Status
ENCASHMENT_REF = 'payslip'


def dues_deadline(exit_date, today: date | None = None) -> dict | None:
    """When a leaver's final dues are due: exit date + the approved labour.final_settlement_days, with the days left
    (negative when late). None without an exit date or before the rule is approved."""
    if not exit_date:
        return None
    exit_ = exit_date if isinstance(exit_date, date) else date.fromisoformat(str(exit_date))
    rule = approved_value('labour.final_settlement_days', exit_)
    days = rule.get('days') if isinstance(rule, dict) else None
    if not isinstance(days, int) or days < 0:
        return None
    due = exit_ + timedelta(days=days)
    return {'dueDate': due.isoformat(), 'days': days, 'daysLeft': (due - (today or npt_today())).days}


def settlement_runs(company_id: str, employee_id: str | None = None):
    """Final settlement runs that still count (not cancelled), optionally only those naming the employee."""
    qs = (PayrollRun.objects.for_company(company_id).filter(run_type=RunType.FINAL_SETTLEMENT)
          .exclude(status=RunStatus.CANCELLED))
    return qs.filter(params__employeeIds__contains=[str(employee_id)]) if employee_id else qs


def _settled_exits(company_id: str, runs: list[dict]) -> dict[tuple[str, str], str | None]:
    """{(run id, employee id): the exit date the run settles}. A locked run settled the exit recorded on its payslip
    (older runs: the employee's exit date if it is inside the run's period, as the run could only settle such an
    exit); a run not locked yet settles the employee's exit date as it is now."""
    named = {str(e) for r in runs for e in (r['params'] or {}).get('employeeIds') or []}
    exits = {str(k): iso(v) for k, v in Employee.objects.for_company(company_id).filter(pk__in=[_uuid(e) for e in named])
             .values_list('id', 'exit_date')}
    recorded = {(str(r), str(e)): ((snap or {}).get('settlement') or {}).get('exitDate')
                for r, e, snap in Payslip.objects.filter(run_id__in=[r['id'] for r in runs if r['locked_at']])
                .values_list('run_id', 'employee_id', 'inputs_snapshot')}
    out: dict[tuple[str, str], str | None] = {}
    for r in runs:
        for e in (r['params'] or {}).get('employeeIds') or []:
            key, now = (str(r['id']), str(e)), exits.get(str(e))
            if not r['locked_at']:
                out[key] = now
            elif recorded.get(key):
                out[key] = recorded[key]
            else:
                out[key] = now if now and r['period__start_ad'].isoformat() <= now <= r['period__end_ad'].isoformat() else None
    return out


def _runs(qs) -> list[dict]:
    return list(qs.values('id', 'params', 'status', 'locked_at', 'period__start_ad', 'period__end_ad'))


def assert_one_settlement(company_id: str, employee_id: str, exit_date: str) -> None:
    """One settlement per exit: refuse another while one is open, or when a locked one already settled this exit (a
    cancelled run does not count; an employee rehired and leaving again gets a new settlement)."""
    found = _runs(settlement_runs(company_id, employee_id))
    exits = _settled_exits(company_id, found)
    for r in found:
        if not r['locked_at']:
            raise ConflictError(f"this employee already has a final settlement in progress (run {r['id']}, {r['status']}); "
                                'continue or cancel that run instead')
        if exits.get((str(r['id']), str(employee_id))) == exit_date:
            raise ConflictError(f"this exit was already settled by run {r['id']} ({r['status']}); pay any difference with a "
                                'supplementary or arrears run')


def settled_period(company_id: str, exit_date: str) -> dict:
    """The payroll period that contains the exit date (created from the BS calendar if it does not exist yet)."""
    from .runs import ensure_period
    bs = ad_to_bs(exit_date)
    return ensure_period(company_id, bs.year, bs.month)


def settled_employee_ids(company_id: str, start_ad: str, end_ad: str) -> dict[str, str]:
    """{employee id: settlement run id} for leavers whose settled exit falls in [start, end]."""
    found = _runs(settlement_runs(company_id))
    if not found:
        return {}
    out: dict[str, str] = {}
    for (rid, eid), exit_ in _settled_exits(company_id, found).items():
        if exit_ and start_ad <= exit_ <= end_ad:
            out[eid] = rid
    return out


def _uuid(v: str):
    from uuid import UUID
    return UUID(str(v))


def regular_payslip(company_id: str, employee_id: str, period_id: str) -> dict | None:
    """The employee's payslip in the LOCKED regular run of a period, if any (what was already paid)."""
    return (Payslip.objects.filter(run__company_id=company_id, run__period_id=period_id, run__run_type=RunType.REGULAR,
                                   run__locked_at__isnull=False, employee_id=employee_id)
            .values('id', 'run_id', 'flags', 'paid_days').first())


def assert_regular_run_lockable(company_id: str, run: dict, period: dict) -> None:
    """A regular run computed before a settlement was created may still include the settled leaver: recalculate it."""
    settled = settled_employee_ids(company_id, period['start_ad'], period['end_ad'])
    if not settled:
        return
    clash = list(Payslip.objects.filter(run_id=run['id'], employee_id__in=list(settled))
                 .values_list('employee__emp_code', flat=True).order_by('employee__emp_code'))
    if clash:
        raise ConflictError(f"{', '.join(clash)} {'is' if len(clash) == 1 else 'are'} paid by a final settlement for this period; "
                            'calculate this run again (settled leavers are left out) before locking it')


def assert_settlement_lockable(company_id: str, run: dict) -> None:
    """A settlement that carried salary cannot be locked once a regular run paid the same period (recalculate it)."""
    for snap, eid in Payslip.objects.filter(run_id=run['id']).values_list('inputs_snapshot', 'employee_id'):
        if 'settlement' not in (snap or {}):
            raise ConflictError('this settlement was calculated before the settlement rules were corrected; calculate it again '
                                'before locking it')
        st = (snap or {}).get('settlement') or {}
        if st.get('salaryCarried') and st.get('periodId') and regular_payslip(company_id, str(eid), st['periodId']):
            raise ConflictError('the regular run of the settled period has been locked with this employee since the settlement was '
                                'calculated; calculate the settlement again (it then pays the settlement items only)')


def leave_balances(employee_id: str) -> list[dict]:
    """Balances of the employee's encashable leave types, overdrawn ones included (the amount paid is the net, as before):
    [{'leaveTypeId', 'code', 'days'}] with days as a string, types with a zero balance left out."""
    rows = (LeaveLedger.objects.filter(employee_id=employee_id, leave_type__encashable=True)
            .values('leave_type_id', 'leave_type__code')
            .annotate(days=Coalesce(Sum('delta_days'), Value(Decimal('0')), output_field=DecimalField()))
            .order_by('leave_type__code'))
    return [{'leaveTypeId': str(r['leave_type_id']), 'code': r['leave_type__code'], 'days': str(r['days'])}
            for r in rows if r['days'] != 0]


def assert_balances_unchanged(run_id: str) -> None:
    """Lock of a settlement: the leave it encashes must still be the balance (leave taken or allocated since the
    calculation would make the ledger and the pay disagree)."""
    paid = set(PayslipLine.objects.filter(payslip__run_id=run_id, component_code='LEAVE_ENCASH', amount__gt=0)
               .values_list('payslip_id', flat=True))
    for pid, eid, snap in Payslip.objects.filter(pk__in=paid).values_list('id', 'employee_id', 'inputs_snapshot'):
        if 'encashment' not in (snap or {}):
            continue
        posted = LeaveLedger.objects.filter(employee_id=eid, reason=LeaveLedger.Reason.ENCASHMENT, ref_type=ENCASHMENT_REF, ref_id=pid)
        if posted.exists():
            continue
        then = {i['leaveTypeId']: Decimal(str(i['days'])) for i in snap['encashment']}
        now = {i['leaveTypeId']: Decimal(i['days']) for i in leave_balances(str(eid))}
        if then != now:
            raise ConflictError('the leave balance changed since the settlement was calculated; calculate it again before locking')


def debit_encashment(run_id: str, actor_id: str | None) -> int:
    """Lock of a settlement: post the encashment to the leave ledger, once per (payslip, leave type): each encashable
    type's balance at calculation is cleared (an overdrawn type is brought back to zero, as its days were netted in
    the amount paid). Running it again never posts twice. Returns the number of ledger rows written."""
    from hajiri.leave.service import post_encashment
    written = 0
    paid = set(PayslipLine.objects.filter(payslip__run_id=run_id, component_code='LEAVE_ENCASH', amount__gt=0)
               .values_list('payslip_id', flat=True))
    for pid, eid, snap in Payslip.objects.filter(pk__in=paid).values_list('id', 'employee_id', 'inputs_snapshot'):
        for item in (snap or {}).get('encashment') or []:
            days = Decimal(str(item['days']))
            if days == 0:
                continue
            done = LeaveLedger.objects.filter(employee_id=eid, leave_type_id=item['leaveTypeId'], reason=LeaveLedger.Reason.ENCASHMENT,
                                              ref_type=ENCASHMENT_REF, ref_id=pid).exists()
            if done:
                continue
            post_encashment(str(eid), item['leaveTypeId'], float(days), ref_type=ENCASHMENT_REF, ref_id=str(pid), posted_by=actor_id)
            written += 1
    return written
