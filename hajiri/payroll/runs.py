"""
Pay runs (port of payroll/service.ts): periods from the BS calendar, pre-flight checks, computing every payslip with
engines.payroll, HR review, approval and lock, publishing payslips, and the Bonus Act allocation. Every function takes
the ACTIVE company id and reads only that company's rows.
"""
from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from typing import Any

from django.db import transaction
from django.db.backends.postgresql.psycopg_any import DateRange
from django.db.models import (BooleanField, Case, Count, DecimalField, Exists, ExpressionWrapper, F, OuterRef, Prefetch, Q,
                              Subquery, Sum, UUIDField, Value, When)
from django.db.models.functions import Coalesce, Greatest, Now

from engines.bs_calendar import BsRangeError, ad_to_bs, bs_month_bounds, fiscal_year, fiscal_year_of
from engines.payroll import PayrollError, compute_payslip
from engines.payroll.formula import FormulaError
from engines.payroll.numeric import ENGINE_CONTEXT, D, dmin, to_dp, to_fixed

from hajiri.core.audit import audit
from hajiri.core.bsdate import bs_month_name
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError, UnprocessableError
from hajiri.core.scoping import as_uuid
from hajiri.core.signing import require_payroll_approval, sign_approval
from hajiri.core.settings_store import get_setting
from hajiri.db.models import (AttendanceChangeRequest, AttendanceDay, AuditLog, Employee, LeaveLedger, LeaveRequest, Loan, LoanInstallment,
                              OtSlip, PayrollInput,
                              PayrollPeriod, PayrollRun, Payslip, PayslipLine, RegularisationRequest, SalaryAssignment,
                              SalaryComponent, SalaryStructureVersion, TaxDeclaration, TaxDeclarationRequest)
from hajiri.notifications.service import notify, user_id_for_employee

from . import completeness, settlement
from .compliance_service import (claim_releases, effective_cit, hold_preflight, opening_balance, release_run_claims,
                                 settle_run_releases, sync_run_holds, with_release_component)
from .numbers import fx, iso, iso_ms, range_text, round_half_up
from .queries import MONEY, count_of, in_fiscal_window, latest_days, locked_payslips, sum_of, tuple_at_most, tuple_before
from .rules import pending_in_force, resolve_rules

Run = PayrollRun
RunType, RunStatus = PayrollRun.RunType, PayrollRun.Status
Day = AttendanceDay.Status
COMPUTABLE = (RunStatus.DRAFT, RunStatus.PREFLIGHT_FAILED, RunStatus.COMPUTED, RunStatus.REVIEWED)
RETIREMENT_EE = ('SSF_EE', 'PF_EE', 'CIT')
DECL_AMOUNTS = ('life_premium', 'health_premium', 'cit_monthly', 'medical_cost', 'other_retirement_annual', 'donation', 'cit_prev_monthly')


def _period(r: dict) -> dict:
    out = dict(r)
    out['id'] = str(out['id'])
    out['company_id'] = str(out['company_id'])
    out['start_ad'] = iso(out['start_ad'])
    out['end_ad'] = iso(out['end_ad'])
    return out


def _run(r: dict) -> dict:
    out = dict(r)
    for k in ('id', 'company_id', 'period_id', 'references_run_id', 'maker_id', 'checker_id'):
        if out.get(k) is not None:
            out[k] = str(out[k])
    out['params'] = out.get('params') or {}
    return out


def periods(company_id: str):
    return PayrollPeriod.objects.for_company(company_id)


def runs(company_id: str):
    return PayrollRun.objects.for_company(company_id)


def get_period(company_id: str, period_id: str) -> dict:
    r = periods(company_id).filter(pk=as_uuid(period_id)).values().first()
    if not r:
        raise NotFoundError('payroll period not found')
    return _period(r)


def ensure_period(company_id: str, bs_year: int, bs_month: int) -> dict:
    """Raises BsRangeError outside the calendar table (the route turns it into a 400)."""
    b = bs_month_bounds(bs_year, bs_month)
    p, _ = PayrollPeriod.objects.update_or_create(
        company_id=company_id, bs_year=bs_year, bs_month=bs_month, defaults={'days': b['days']},
        create_defaults={'days': b['days'], 'start_ad': b['startAd'], 'end_ad': b['endAd']})
    return _period(periods(company_id).filter(pk=p.pk).values().get())


def get_run(company_id: str, run_id: str) -> dict:
    r = runs(company_id).filter(pk=as_uuid(run_id)).values().first()
    if not r:
        raise NotFoundError('payroll run not found')
    return _run(r)


def payroll_policy(company_id: str) -> dict:
    v = get_setting(company_id, 'payroll.policy', {}) or {}
    num = lambda k, d: v[k] if isinstance(v.get(k), (int, float)) and not isinstance(v.get(k), bool) else d  # noqa: E731
    enc = v.get('encashmentDivisor')
    return {
        'prorationBasis': v.get('prorationBasis') or 'bs_calendar_days',
        'hourlyDivisor': num('hourlyDivisor', 208),
        'rounding': 'paisa' if v.get('rounding') == 'paisa' else 'half_up_rupee',
        'includeEmployerContributionInIncome': v.get('includeEmployerContributionInIncome') is not False,
        'fullTime': True,
        'payDay': num('payDay', 25),
        # Four-eyes is on unless an administrator saved it off (a company that never saved the setting has it on).
        'separateApprover': v.get('separateApprover') is not False,
        'encashmentDivisor': 'bs_days' if enc is None else (str(enc) if not isinstance(enc, bool) else str(enc).lower()),
        'publishOnLock': v.get('publishOnLock') is True,
        # How working days with no shift, roster or shift assignment are paid (completeness.py). Every company
        # is 'undecided' until HR chooses, and pre-flight stops while such days exist.
        'unscheduledDays': v['unscheduledDays'] if v.get('unscheduledDays') in completeness.POLICIES else 'undecided',
        # Daily and hourly wages (defaults for the company to confirm): the days a daily
        # wage pays ('paid_days': the days a monthly salary pays, weekly offs and holidays included; 'worked_days':
        # without them) and the hours of a wage day (an hourly rate's day, a daily rate's hour).
        'dailyWageDays': 'worked_days' if v.get('dailyWageDays') == 'worked_days' else 'paid_days',
        'dailyWageHours': num('dailyWageHours', 8) if 0 < num('dailyWageHours', 8) <= 24 else 8,
    }


# ---------------------------------------------------------------- pre-flight (step 1)

EMPLOYEE_FIELDS = ('id', 'emp_code', 'name_en', 'name_ne', 'gender', 'marital_status', 'is_resident', 'regime', 'remote_area_class',
                   'disability', 'ot_eligible', 'festival_month', 'join_date', 'exit_date')


def _window_segments(assignments, start: date, end: date) -> tuple[dict | None, list[dict] | None]:
    """The assignment that applies to the window (open-ended first, then the latest start) and every overlapping one
    clipped to the window, oldest first."""
    if not assignments:
        return None, None
    stop = end + timedelta(days=1)
    pick = max(assignments, key=lambda a: (a.valid.upper is None, a.valid.lower or date.min))
    segs = []
    for a in sorted(assignments, key=lambda a: a.valid.lower or date.min):
        lo = max(a.valid.lower or start, start)
        hi = min(a.valid.upper or stop, stop)
        segs.append({'base_amounts': a.base_amounts, 'from': lo.isoformat(), 'days': (hi - lo).days,
                     'wage_basis': a.wage_basis, 'wage_rate': _rate(a.wage_rate)})
    return {'structure_version_id': str(pick.structure_version_id), 'base_amounts': pick.base_amounts,
            'valid': range_text(pick.valid), 'wage_basis': pick.wage_basis, 'wage_rate': _rate(pick.wage_rate)}, segs


def _rate(v) -> str | None:
    return None if v is None else to_fixed(D(v), 2)


def mixed_wage(segments: list[dict] | None) -> bool:
    """Whether the salary in a period changes to, from or within a daily or hourly wage (pay runs refuse it)."""
    segs = [s for s in segments or [] if s['days'] > 0]
    return len(segs) > 1 and any((s.get('wage_basis') or 'monthly') != 'monthly' for s in segs)


def wage_rates(assignment: dict, base_amounts: dict, policy: dict) -> tuple[Decimal, Decimal]:
    """(hourly wage, day's wage) as overtime uses them: a monthly salary's basic ÷ the hourly divisor, a daily rate ÷ the
    hours of a wage day, an hourly rate; the day's wage is the hourly wage times the hours of a wage day, or the daily
    rate."""
    hours = D(policy['dailyWageHours'])
    basis = assignment.get('wage_basis') or 'monthly'
    if basis == 'daily':
        rate = D(assignment['wage_rate'])
        return rate / hours, rate
    if basis == 'hourly':
        rate = D(assignment['wage_rate'])
        return rate, rate * hours
    hourly = D(base_amounts.get('BASIC') or 0) / D(policy['hourlyDivisor'])
    return hourly, hourly * hours


# Paid leave days of a period (for an hourly wage): leave and half-day leave that is not unpaid.
PAID_LEAVE = Coalesce(Sum(Case(
    When(status=AttendanceDay.Status.ON_LEAVE, flags__contains=[{'kind': 'UnpaidLeave'}], then=Value(Decimal('0'))),
    When(status=AttendanceDay.Status.ON_LEAVE, then=Value(Decimal('1'))),
    When(status=AttendanceDay.Status.HALF_DAY_LEAVE, flags__contains=[{'kind': 'UnpaidLeave'}], then=Value(Decimal('0'))),
    When(status=AttendanceDay.Status.HALF_DAY_LEAVE, then=Value(Decimal('0.5'))),
    When(status=AttendanceDay.Status.ABSENT, flags__contains=[{'kind': 'HalfDayLeave'}],
         then=Case(When(flags__contains=[{'kind': 'UnpaidLeave'}], then=Value(Decimal('0'))), default=Value(Decimal('0.5')))),
    default=Value(Decimal('0')), output_field=DecimalField())), Value(Decimal('0')), output_field=DecimalField())


def wage_units(employee_id: str, basis: str, from_: str, to: str, paid_days: Decimal, policy: dict) -> Decimal:
    """
    The days or hours a daily or hourly wage pays in [from, to]:
    - daily: the paid days of a monthly salary (days employed less loss of pay); with dailyWageDays 'worked_days', less
      the weekly offs, holidays and off-shift days among them (work on those days is overtime, paid by day type).
    - hourly: the hours worked in normal time (worked minutes less the overtime minutes, which overtime pays) plus paid
      leave at the hours of a wage day.
    """
    days = latest_days().filter(employee_id=employee_id, local_date__range=(from_, to))
    if basis == 'daily':
        if policy['dailyWageDays'] != 'worked_days':
            return max(D(0), paid_days)
        off = days.filter(status__in=(Day.WEEKLY_OFF, Day.HOLIDAY, Day.OFF_SHIFT)).count()
        return max(D(0), paid_days - D(off))
    a = days.aggregate(normal=Coalesce(Sum(Greatest(F('worked_min') - F('ot_min'), Value(0))), Value(0)), leave=PAID_LEAVE)
    return to_dp(D(a['normal']) / D(60) + D(a['leave']) * D(policy['dailyWageHours']), 2)


def run_placements(company_id: str, emps: list[dict], end_ad: str) -> dict[str, dict]:
    """Where each person worked on their last employed day of the period: the
    placement a payslip keeps, so labour cost stays with the cost centre it was paid under. Someone with no assignment
    that day gets a placement with no cost centre."""
    from hajiri.db.models import Contractor, CostCentre, WorkerCategory
    from hajiri.workforce.placement import placements
    by_day: dict[str, list[str]] = {}
    for e in emps:
        last = min(end_ad, e['exit_date']) if e['exit_date'] else end_ad
        by_day.setdefault(last, []).append(e['id'])
    found: dict[str, dict] = {}
    for day, ids in by_day.items():
        for eid, p in placements(company_id, date.fromisoformat(day), ids).items():
            found[eid] = {**p, 'on': day}
    names = lambda model, col, ids: {str(i): (c, n) for i, c, n in model.objects.for_company(company_id)  # noqa: E731
                                     .filter(pk__in=ids).values_list('id', 'code', col)}
    cc = names(CostCentre, 'name_en', {p['cost_centre_id'] for p in found.values() if p['cost_centre_id']})
    cat = names(WorkerCategory, 'name_en', {p['worker_category_id'] for p in found.values() if p['worker_category_id']})
    sup = names(Contractor, 'name', {p['contractor_id'] for p in found.values() if p['contractor_id']})
    out = {}
    for day, ids in by_day.items():
        for eid in ids:
            found.setdefault(eid, {'on': day, 'org_unit_id': None, 'branch_id': None, 'cost_centre_id': None,
                                   'cost_centre_source': None, 'worker_category_id': None, 'engagement_type': None,
                                   'contractor_id': None})
    for eid, p in found.items():
        c, k, s = cc.get(p['cost_centre_id']), cat.get(p['worker_category_id']), sup.get(p['contractor_id'])
        out[eid] = {'on': p['on'], 'orgUnitId': p['org_unit_id'], 'branchId': p['branch_id'],
                    'costCentreId': p['cost_centre_id'], 'costCentreCode': c[0] if c else None, 'costCentreName': c[1] if c else None,
                    'costCentreSource': p['cost_centre_source'], 'workerCategoryId': p['worker_category_id'],
                    'workerCategory': k[1] if k else None, 'engagementType': p['engagement_type'],
                    'contractorId': p['contractor_id'], 'contractor': s[1] if s else None}
    return out


def active_employees(company_id: str, p: dict, run: dict) -> list[dict]:
    """Employees employed during the period (or the run's named ones), with their salary assignment for the period
    and every assignment overlapping it (a revision inside the month)."""
    only = run.get('params', {}).get('employeeIds')
    start, end = date.fromisoformat(p['start_ad']), date.fromisoformat(p['end_ad'])
    window = SalaryAssignment.objects.filter(valid__overlap=DateRange(start, end, '[]'))
    qs = (Employee.objects.for_company(company_id)
          .filter(Q(join_date__isnull=True) | Q(join_date__lte=end), Q(exit_date__isnull=True) | Q(exit_date__gte=start))
          .prefetch_related(Prefetch('salary_assignments', queryset=window, to_attr='in_window'))
          .order_by('emp_code').only(*EMPLOYEE_FIELDS))
    if isinstance(only, list):
        qs = qs.filter(pk__in=[as_uuid(i) for i in only])
    if run.get('run_type') == RunType.REGULAR:
        # A leaver whose final settlement pays this period is not paid again by the regular run.
        settled = settlement.settled_employee_ids(company_id, p['start_ad'], p['end_ad'])
        if settled:
            qs = qs.exclude(pk__in=[as_uuid(i) for i in settled])
    out = []
    for e in qs:
        row = {k: getattr(e, k) for k in EMPLOYEE_FIELDS}
        row['id'] = str(e.id)
        row['join_date'], row['exit_date'] = iso(e.join_date), iso(e.exit_date)
        row['assignment'], row['segments'] = _window_segments(e.in_window, start, end)
        out.append(row)
    if run.get('run_type'):
        # Contract labour of a supplier not paid through payroll, and worker categories marked not paid through
        # payroll, are not in pay runs; pre-flight lists them.
        from hajiri.workforce.eligibility import ot_overrides, payroll_exclusions
        left_out = payroll_exclusions(company_id, out, end)
        out = [r for r in out if r['id'] not in left_out]
        # A worker category may override overtime eligibility; attendance applied the same rule day by day.
        over = ot_overrides(company_id, out, end)
        for r in out:
            r['ot_eligible'] = over.get(r['id'], r['ot_eligible'])
    return out


def left_out_of_payroll(company_id: str, p: dict, run: dict) -> dict[str, str]:
    """{emp_code: reason} for the people employed in the period whom pay runs leave out (worker category or contract
    labour; workforce/eligibility.py)."""
    from hajiri.workforce.eligibility import payroll_exclusions
    rows = active_employees(company_id, p, {**run, 'run_type': None})
    reasons = payroll_exclusions(company_id, rows, date.fromisoformat(p['end_ad']))
    return {r['emp_code']: reasons[r['id']] for r in rows if r['id'] in reasons}


def settlement_exit(company_id: str, run: dict) -> str | None:
    """The exit date (ISO) of the employee a final settlement run settles, if the employee has one."""
    if run['run_type'] != RunType.FINAL_SETTLEMENT:
        return None
    only = run['params'].get('employeeIds') or []
    ex = (Employee.objects.for_company(company_id).filter(pk__in=[as_uuid(i) for i in only])
          .values_list('exit_date', flat=True).first())
    return iso(ex) if ex else None


def pay_period(company_id: str, run: dict, p: dict) -> dict:
    """The period whose days a run pays. A final settlement pays the month of the exit (the settled period), which
    may be before the period the run was created in (settling a month later is common); every other run pays its own
    period. Tax, year-to-date figures and statutory rules always follow the run's own period (when it is paid)."""
    exit_ = settlement_exit(company_id, run)
    if not exit_ or exit_ >= p['start_ad']:
        return p
    return settlement.settled_period(company_id, exit_)


def components_for(company_id: str, structure_version_id: str) -> list[dict]:
    v = (SalaryStructureVersion.objects.for_company(company_id).filter(pk=as_uuid(structure_version_id))
         .values_list('components', flat=True).first())
    if v is None:
        raise BadRequestError('salary structure version not found')
    codes = [c['code'] for c in v]
    r = SalaryComponent.objects.for_company(company_id).filter(code__in=codes, active=True).values()
    return [{'code': c['code'], 'type': c['type'], 'nameEn': c['name_en'], 'nameNe': c['name_ne'], 'formula': c['formula'],
             'condition': c['condition'], 'dependsOnPaymentDays': c['depends_on_payment_days'], 'taxable': c['taxable'],
             'statutory': c['statutory'], 'rounding': c['rounding'], 'sortOrder': c['sort_order'],
             **({'allowNegative': True} if c['allow_negative'] and c['type'] == SalaryComponent.Type.EARNING else {})} for c in r]


def salary_day_employees(company_id: str, run: dict, pp: dict, emps: list[dict]) -> list[dict]:
    """The employees (with a salary assignment) whose salary days this run pays: everyone in a regular run; in a final
    settlement, the leaver unless a locked regular run already paid the settled month. Other runs pay no days."""
    if run['run_type'] == RunType.REGULAR:
        return [e for e in emps if e['assignment']]
    if run['run_type'] == RunType.FINAL_SETTLEMENT:
        return [e for e in emps if e['assignment'] and not settlement.regular_payslip(company_id, e['id'], pp['id'])]
    return []


def no_shift_link(p: dict) -> str:
    """The no-shift report of a period on screen."""
    return f"/payroll/no-shift?year={p['bs_year']}&month={p['bs_month']}"


def _settlement_checks(company_id: str, run: dict, run_period: dict, pp: dict, blockers: list[dict], warnings: list[dict]) -> None:
    """Pre-flight of a final settlement: the exit must be inside (or before) the run's period, and the salary of the
    settled period is paid once: by a locked regular run, or by this settlement."""
    exit_ = settlement_exit(company_id, run)
    if not exit_:
        return
    if exit_ > run_period['end_ad']:
        blockers.append({'code': 'exit_after_period', 'message': f'The exit date ({exit_}) is after this period; settle the employee in '
                                                                 'the period that contains the exit date or a later one', 'count': 1})
        return
    eid = str(run['params']['employeeIds'][0])
    label = f"{bs_month_name(pp['bs_year'], pp['bs_month'])} {pp['bs_year']}"
    due = settlement.dues_deadline(exit_)
    if due:
        late = due['daysLeft'] < 0
        warnings.append({'code': 'settlement_late' if late else 'settlement_due', 'count': 1, 'dueDate': due['dueDate'],
                         'message': f"Final dues are due within {due['days']} days of the exit ({exit_}), by {due['dueDate']} "
                                    '(Labour Act Sec 148)'
                                    + (f"; {-due['daysLeft']} days late, so pay them as soon as possible" if late
                                       else f"; {due['daysLeft']} days left")})
    if pp['id'] != run_period['id']:
        warnings.append({'code': 'settles_earlier_period', 'count': 1,
                         'message': f'The exit ({exit_}) is in {label}: this settlement pays the days worked in {label}, '
                                    'with tax worked out in the month it is paid'})
    paid = settlement.regular_payslip(company_id, eid, pp['id'])
    if paid:
        warnings.append({'code': 'salary_paid_by_regular_run', 'count': 1,
                         'message': f'The locked regular run of {label} already paid this employee up to the exit; this settlement pays '
                                    'the settlement items only (leave encashment, festival allowance, notice, loans), not the salary again'})
        return
    open_regular = list(Payslip.objects.filter(run__company_id=company_id, run__period_id=pp['id'], run__run_type=RunType.REGULAR,
                                               run__locked_at__isnull=True, employee_id=eid)
                        .exclude(run__status=RunStatus.CANCELLED).values_list('run_id', flat=True))
    if open_regular:
        warnings.append({'code': 'regular_run_includes_leaver', 'count': len(open_regular),
                         'message': f'The regular run of {label} was calculated with this employee; calculate it again before locking it '
                                    '(the leaver is paid by this settlement, not by the regular run)'})


def is_festival_run(run: dict) -> bool:
    """An off-cycle run that pays the festival allowance ahead of the regular run (services.create_festival_run)."""
    return run.get('run_type') == RunType.OFF_CYCLE and bool((run.get('params') or {}).get('festival'))


def open_festival_run(company_id: str, fy_start_ad: str, fy_end_ad: str, *, exclude: str | None = None):
    """A festival allowance run of the fiscal year that is neither locked nor cancelled (its id), or None."""
    qs = (runs(company_id).filter(run_type=RunType.OFF_CYCLE, params__festival=True, locked_at__isnull=True,
                                  period__start_ad__range=(fy_start_ad, fy_end_ad))
          .exclude(status=RunStatus.CANCELLED))
    if exclude:
        qs = qs.exclude(pk=exclude)
    return qs.values_list('id', flat=True).first()


def _festival_checks(company_id: str, run: dict, p: dict, emps: list[dict], blockers: list[dict], warnings: list[dict]) -> None:
    """Festival allowance paid once a year: a festival run and an open regular run of the same fiscal year must not both
    pay it (each sees only LOCKED payslips as paid)."""
    fy = fiscal_year_of(ad_to_bs(p['start_ad']))
    if run['run_type'] == RunType.REGULAR:
        other = open_festival_run(company_id, fy.start_ad, fy.end_ad)
        if other:
            blockers.append({'code': 'festival_run_open', 'count': 1, 'to': f'/payroll/runs/{other}',
                             'message': 'A festival allowance run of this fiscal year is open. Lock or cancel it first, so '
                                        'nobody is paid the allowance twice'})
        return
    if not is_festival_run(run):
        return
    if open_festival_run(company_id, fy.start_ad, fy.end_ad, exclude=run['id']):
        blockers.append({'code': 'festival_run_open', 'count': 1,
                         'message': 'Another festival allowance run of this fiscal year is open'})
    in_regular = list(PayslipLine.objects.for_company(company_id).filter(
        component_code='FESTIVAL', payslip__run__run_type=RunType.REGULAR,
        payslip__run__locked_at__isnull=True, payslip__run__period__start_ad__range=(fy.start_ad, fy.end_ad))
        .exclude(payslip__run__status=RunStatus.CANCELLED).values_list('payslip__employee__emp_code', flat=True).distinct())
    if in_regular:
        blockers.append({'code': 'festival_in_open_regular', 'count': len(in_regular), 'employees': sorted(in_regular),
                         'message': 'An open regular run already pays these people their festival allowance. Lock or '
                                    'recompute that run first'})
    paid, wages = [], []
    for e in emps:
        if not e['assignment']:
            continue
        if (e['assignment'].get('wage_basis') or 'monthly') != 'monthly':
            wages.append(e['emp_code'])
        elif year_to_date(e['id'], fy.start_ad, p['start_ad'], exclude_run=run['id'])['festival']:
            paid.append(e['emp_code'])
    if paid:
        warnings.append({'code': 'festival_already_paid', 'count': len(paid), 'employees': paid,
                         'message': 'Already paid their festival allowance this fiscal year; not in this run'})
    if wages:
        warnings.append({'code': 'festival_wage_earners', 'count': len(wages), 'employees': wages,
                         'message': "On a daily or hourly wage: the allowance (one month's basic) is not worked out for them. "
                                    'Pay it as a one-time FESTIVAL input'})


def preflight(company_id: str, run: dict) -> dict:
    run_period = get_period(company_id, run['period_id'])
    # The days paid: the settled period for a final settlement, the run's own period otherwise.
    p = pay_period(company_id, run, run_period)
    blockers: list[dict] = []
    warnings: list[dict] = []
    emps = active_employees(company_id, p, run)
    ids = [e['id'] for e in emps]
    in_period = {'local_date__range': (p['start_ad'], p['end_ad'])}
    days = latest_days().filter(employee_id__in=ids, **in_period)
    if run['run_type'] == RunType.FINAL_SETTLEMENT:
        _settlement_checks(company_id, run, run_period, p, blockers, warnings)
    if run['run_type'] == RunType.REGULAR:
        settled = settlement.settled_employee_ids(company_id, p['start_ad'], p['end_ad'])
        if settled:
            codes = list(Employee.objects.filter(pk__in=[as_uuid(i) for i in settled]).order_by('emp_code').values_list('emp_code', flat=True))
            warnings.append({'code': 'settled_leavers', 'count': len(codes), 'employees': codes,
                             'message': 'Leavers paid by their final settlement are not in this run'})
    if run['run_type'] == RunType.ARREARS:
        _arrears_checks(company_id, run, blockers, warnings)
    _festival_checks(company_id, run, p, emps, blockers, warnings)
    if run['run_type'] in OT_RUNS:
        mixed = [e['emp_code'] for e in emps if e['assignment'] and mixed_wage(e['segments'])]
        if mixed:
            blockers.append({'code': 'wage_basis_changes', 'count': len(mixed), 'employees': mixed,
                             'message': 'The salary changes to, from or within a daily or hourly wage inside the period. Start '
                                        'the new salary on the first day of a period, or pay the difference as a one-time input'})
        from hajiri.workforce import allowances
        night_rules = [r for r in allowances.rules_in_force(company_id, date.fromisoformat(p['start_ad']),
                                                            date.fromisoformat(p['end_ad'])) if r['kind'] == 'night']
        if night_rules and not allowances.night_window(company_id):
            warnings.append({'code': 'night_window_off', 'count': len(night_rules), 'employees': [r['code'] for r in night_rules],
                             'message': 'Night allowance rules are in force, but the night window is off in Settings > '
                                        'Attendance, so no night allowance is paid'})
    left_out = left_out_of_payroll(company_id, p, run)
    if left_out:
        warnings.append({'code': 'not_paid_through_payroll', 'count': len(left_out),
                         'employees': [f'{code}: {why}' for code, why in sorted(left_out.items())],
                         'message': 'Contract labour, contract workers and worker categories not paid through payroll are not in this run'})

    unlocked = days.filter(locked_at__isnull=True).count()
    if unlocked > 0 and run['run_type'] == RunType.REGULAR:
        blockers.append({'code': 'attendance_not_locked', 'message': 'Attendance for the period is not locked yet', 'count': unlocked})

    missing_rows = (Employee.objects.filter(pk__in=ids).order_by('emp_code')
                    .values_list('emp_code', ExpressionWrapper(Q(bank_account_enc__isnull=True), output_field=BooleanField()),
                                 ExpressionWrapper(Q(pan_enc__isnull=True), output_field=BooleanField()),
                                 ExpressionWrapper(Q(regime=Employee.Regime.SSF, ssf_id__isnull=True), output_field=BooleanField()),
                                 ExpressionWrapper(Q(regime=Employee.Regime.PF, pf_id__isnull=True), output_field=BooleanField())))
    labels = ('bank account', 'PAN', 'SSF id', 'PF id')
    missing = [(code, ', '.join(label for label, gone in zip(labels, flags) if gone)) for code, *flags in missing_rows]
    missing = [m for m in missing if m[1]]
    if missing:
        blockers.append({'code': 'missing_master_data', 'message': 'Employees missing bank/PAN/SSF details', 'count': len(missing),
                         'employees': [f'{code}: {what}' for code, what in missing]})

    no_assign = [e for e in emps if not e['assignment']]
    if no_assign:
        blockers.append({'code': 'no_salary_assignment', 'message': 'Employees without a salary assignment for the period',
                         'count': len(no_assign), 'employees': [e['emp_code'] for e in no_assign]})
    # No pay without a schedule or an attendance record: unscheduled days by the company's decision, and
    # days that were never calculated.
    paid_days_of = salary_day_employees(company_id, run, p, emps)
    if paid_days_of:
        completeness.schedule_checks(paid_days_of, p, payroll_policy(company_id)['unscheduledDays'],
                                     bool(p.get('attendance_locked_at')), blockers, warnings, no_shift_link(p))

    incomplete = list(days.filter(status=Day.INCOMPLETE).values('employee__emp_code').annotate(n=Count('id'))
                      .order_by('employee__emp_code').values_list('employee__emp_code', 'n'))
    if incomplete:
        warnings.append({'code': 'incomplete_days', 'message': 'Days with a missing punch are paid as worked; check them and regularise if needed',
                         'count': sum(n for _, n in incomplete),
                         'employees': [f"{code}: {n} {'day' if n == 1 else 'days'}" for code, n in incomplete]})
    pending_reg = RegularisationRequest.objects.filter(employee_id__in=ids, status=RegularisationRequest.Status.PENDING,
                                                       **in_period).count()
    if pending_reg > 0:
        warnings.append({'code': 'pending_regularisations', 'message': 'Regularisation requests still pending', 'count': pending_reg})
    waiting = changes_waiting(company_id, ids, p)
    if waiting:
        warnings.append({'code': 'attendance_changes_pending', 'count': waiting, 'to': '/approvals?kind=attendance_change_request',
                         'message': 'Attendance entered by hand is waiting for a second approval. Pay includes it only once it is '
                                    'approved; until then its days can show as missing or absent'})
    pending_leave = LeaveRequest.objects.filter(employee_id__in=ids, status=LeaveRequest.Status.PENDING, from_date__lte=p['end_ad'],
                                                to_date__gte=p['start_ad']).count()
    if pending_leave > 0:
        warnings.append({'code': 'pending_leave', 'message': 'Leave requests pending that affect this period', 'count': pending_leave})
    pending_tax = TaxDeclarationRequest.objects.filter(employee_id__in=ids, status=TaxDeclarationRequest.Status.PENDING).count()
    if pending_tax > 0:
        warnings.append({'code': 'pending_tax_savings',
                         'message': 'Tax savings declarations awaiting HR verification (they do not reduce tax until approved)',
                         'count': pending_tax})
    ot_detected = OtSlip.objects.filter(employee_id__in=ids, status=OtSlip.Status.DETECTED, **in_period).count()
    if ot_detected > 0:
        warnings.append({'code': 'ot_unapproved', 'message': 'Detected overtime not yet approved (only approved hours are paid)',
                         'count': ot_detected})
    if run['run_type'] in OT_RUNS:
        approved = OtSlip.objects.filter(employee_id__in=[e['id'] for e in emps if e['ot_eligible']], status=OtSlip.Status.APPROVED,
                                         approved_min__gt=0)
        late = list(late_ot_slips(approved, p['start_ad'])
                    .values('employee__emp_code').annotate(n=Count('id'), m=Sum('approved_min')).order_by('employee__emp_code')
                    .values_list('employee__emp_code', 'n', 'm'))
        if late:
            warnings.append({'code': 'ot_late_approved', 'count': sum(n for _, n, _ in late),
                             'message': 'Overtime from earlier periods approved after those runs were calculated is paid in this run',
                             'employees': [f'{code}: {to_fixed(D(m) / D(60), 2)} h' for code, _, m in late]})
        # The night premium was a setting that paid nothing before this version: say so wherever it now pays.
        night = sorted({code for code, ot in approved.filter(local_date__range=(p['start_ad'], p['end_ad']))
                        .values_list('employee__emp_code', 'attendance_day__ot') if _night_ot(ot, 1)[0]}
                       if night_premium_on(company_id) else ())
        if night:
            warnings.append({'code': 'night_premium', 'count': len(night), 'employees': night,
                             'message': 'Overtime worked in the night window is paid with the night premium, at the rate attendance '
                                        'recorded for each day. Hajiri did not pay this premium before; to leave it unpaid, set the '
                                        'night premium rate to 0 (or switch the night window off) in Settings > Attendance before '
                                        'calculating'})
    from hajiri.expenses.payroll import payout_preview, preview_message
    assigned = [e['id'] for e in emps if e['assignment']]
    payouts = payout_preview(company_id, run['id'], run['run_type'], assigned)
    if payouts['count'] > 0:
        warnings.append({'code': 'expense_payouts', 'message': preview_message(payouts), 'count': payouts['count'],
                         'employees': payouts['employees']})

    if run['run_type'] == RunType.REGULAR:
        # Late-arrival penalties of this month that HR has not applied yet (Attendance, Late penalties).
        from hajiri.attendance_tools.services import extras_policy, penalty_preview
        rule = extras_policy(company_id)['latePenalty']
        if rule.get('enabled'):
            due = [ln for ln in penalty_preview(company_id, p['bs_year'], p['bs_month'], rule)
                   if ln['penaltyDays'] > 0 and not ln['applied']]
            if due:
                warnings.append({'code': 'late_penalties_pending', 'message': 'Late-arrival penalties for this month have not been applied yet',
                                 'count': len(due), 'employees': [f"{ln['empCode']}: {ln['lateDays']} late days" for ln in due]})
    warnings.extend(hold_preflight(company_id, run, assigned))
    # A statutory version that would apply to this period but is not approved is ignored by compute.
    pending_rules = pending_in_force(p['end_ad'])
    if pending_rules:
        warnings.append({'code': 'statutory_rules_pending',
                         'message': 'Statutory rule versions waiting for platform approval are not used for this period',
                         'count': len(pending_rules),
                         'rules': [f"{r['rule_key']} from {r['valid_from_ad']}" for r in pending_rules]})

    # The month's own provenance (hajiri/core/bs_months.py, bs_calendar_month): projected while no official source
    # gives its length.
    from hajiri.core.bs_months import month_status
    cal = month_status(p['bs_year'], p['bs_month'])
    if cal['projected']:
        warnings.append({'code': 'projected_calendar',
                         'message': f"BS {p['bs_year']}-{p['bs_month']:02d} ({cal['label']}) is a projected month, not official: "
                                    f"{cal['note']} This period's dates and number of days ({p['start_ad']} to {p['end_ad']}, "
                                    f"{p['days']} days) may change. Check them against the official patro before locking."})

    joiners = [e['emp_code'] for e in emps if e['join_date'] and p['start_ad'] <= e['join_date'] <= p['end_ad']]
    leavers = [e['emp_code'] for e in emps if e['exit_date'] and p['start_ad'] <= e['exit_date'] <= p['end_ad']]
    return {'ok': not blockers, 'blockers': blockers, 'warnings': warnings,
            'info': {'employees': len(emps), 'joiners': joiners, 'leavers': leavers,
                     'period': {'bsYear': p['bs_year'], 'bsMonth': p['bs_month'], 'startAd': p['start_ad'], 'endAd': p['end_ad'], 'days': p['days']}}}


# ---------------------------------------------------------------- compute (step 3)

def blend_segments(segments: list[dict]) -> dict[str, str]:
    """
    A salary revision inside the period: blend every overlapping assignment's base amounts by the days each one covers,
    so 69,500 for 15 days and 60,000 for 16 days pays the day-weighted figure rather than the newest amount.
    """
    total = sum(sg['days'] for sg in segments)
    if not total:
        return segments[-1]['base_amounts'] if segments else {}
    codes: list[str] = []
    for sg in segments:
        for c in sg['base_amounts']:
            if c not in codes:
                codes.append(c)
    out: dict[str, str] = {}
    with localcontext(ENGINE_CONTEXT):
        for code in codes:
            acc = D(0)
            for sg in segments:
                acc = acc + D(sg['base_amounts'].get(code, 0)) * D(sg['days'])
            out[code] = to_fixed(to_dp(acc / D(total), 2), 2)
    return out


def _days_between(a: str, b: str) -> int:
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def _add_days(a: str, n: int) -> str:
    return (date.fromisoformat(a) + timedelta(days=n)).isoformat()


def months_between(from_ad: str, to_ad: str) -> int:
    """Whole months between two dates (30.44 days each, halves up), at least 0."""
    return max(0, round_half_up(_days_between(from_ad, to_ad) / 30.44))


def _setting_number(v: Any) -> float:
    """A number typed into a setting (NaN for text that is not a number, 0 for blank)."""
    try:
        return float(str(v).strip()) if str(v).strip() else 0.0
    except ValueError:
        return math.nan


def compute_run(company_id: str, run_id: str, actor_id: str, override: dict | None = None) -> dict:
    run = get_run(company_id, run_id)
    if run['status'] not in COMPUTABLE:
        raise ConflictError(f"run is {run['status']}; cannot compute")
    pf = preflight(company_id, run)
    if not pf['ok']:
        # Blockers stop the run unless HR explicitly overrides with a reason; the override is audited.
        roles = (override or {}).get('roles') or ()
        can_override = bool(override and len(override['reason'].strip()) >= 5 and ('hr' in roles or 'admin' in roles))
        if not can_override:
            runs(company_id).filter(pk=run['id']).update(status=RunStatus.PREFLIGHT_FAILED, preflight=pf)
            raise ConflictError('pre-flight blockers must be resolved before computing (HR may override with a reason)', pf)
        pf['info'] = {**pf['info'], 'override': {'reason': override['reason'], 'by': actor_id, 'at': iso_ms(datetime.now(timezone.utc))}}
        audit('preflight_override', 'payroll_run', actor_id=actor_id, row_id=run['id'],
              after={'reason': override['reason'], 'blockers': [b['code'] for b in pf['blockers']]})
    try:
        with transaction.atomic():
            return _compute(company_id, run, actor_id, pf)
    except (PayrollError, FormulaError) as e:
        raise UnprocessableError(str(e))


_HALF_LEAVE = [{'kind': 'HalfDayLeave'}]
_UNPAID = [{'kind': 'UnpaidLeave'}]
_ONE, _HALF = Value(Decimal('1')), Value(Decimal('0.5'))
# Days of loss of pay in the attendance of the period: absences, half days and unpaid leave.
LOSS_OF_PAY = Coalesce(Sum(Case(
    When(status=Day.ABSENT, flags__contains=_HALF_LEAVE, then=Case(When(flags__contains=_UNPAID, then=_ONE), default=_HALF)),
    When(status=Day.ABSENT, then=_ONE),
    When(status=Day.HALF_DAY, then=_HALF),
    When(status=Day.ON_LEAVE, flags__contains=_UNPAID, then=_ONE),
    When(status=Day.HALF_DAY_LEAVE, flags__contains=_UNPAID, then=_HALF),
    default=Value(Decimal('0')), output_field=DecimalField())), Value(Decimal('0')), output_field=DecimalField())


def _zero_money():
    return Value(Decimal('0'), output_field=MONEY)


def year_to_date(employee_id: str, fy_start_ad: str, last_start_ad: str, *, exclude_run: str | None = None,
                 inclusive: bool = True) -> dict:
    """Totals of the employee's locked payslips this fiscal year up to a period start: taxable, TDS, employee
    retirement contributions, employer statutory, gross, and whether a festival allowance was paid (strings)."""
    slips = in_fiscal_window(locked_payslips().filter(employee_id=employee_id), fy_start_ad, last_start_ad, inclusive=inclusive)
    if exclude_run:
        slips = slips.exclude(run_id=exclude_run)
    totals = slips.aggregate(taxable=Coalesce(Sum('taxable'), _zero_money()), tds=Coalesce(Sum('tds'), _zero_money()),
                             er=Coalesce(Sum('employer_statutory'), _zero_money()), gross=Coalesce(Sum('gross'), _zero_money()))
    lines = PayslipLine.objects.filter(payslip__in=slips).aggregate(
        ee=Coalesce(Sum('amount', filter=Q(component_code__in=RETIREMENT_EE)), _zero_money()),
        festival=Count('id', filter=Q(component_code='FESTIVAL')))
    return {**{k: str(v) for k, v in totals.items()}, 'ee': str(lines['ee']), 'festival': lines['festival'] > 0}


def verified_declaration(employee_id: str, fiscal_year_start: int) -> dict | None:
    """The verified tax declaration of the year, amounts as strings."""
    d = (TaxDeclaration.objects.filter(employee_id=employee_id, fiscal_year_start=fiscal_year_start, status=TaxDeclaration.Status.VERIFIED)
         .values(*DECL_AMOUNTS, 'cit_from_month').first())
    if d:
        for k in DECL_AMOUNTS:
            d[k] = str(d[k]) if d[k] is not None else None
    return d


# Runs that pay overtime: the regular run, and a final settlement (a leaver's approved overtime is never lost).
OT_RUNS = (RunType.REGULAR, RunType.FINAL_SETTLEMENT)


def _attendance(employee_id: str, from_: str, to: str) -> dict:
    """Loss-of-pay days, Unscheduled days, and days up to today with no attendance record, in [from, to]."""
    now = completeness.today()
    a = latest_days().filter(employee_id=employee_id, local_date__range=(from_, to)).aggregate(
        lop=LOSS_OF_PAY, unscheduled=Count('id', filter=Q(status=Day.UNSCHEDULED)), rows=Count('id', filter=Q(local_date__lte=now)))
    past = _days_between(from_, min(to, now)) + 1 if from_ <= now else 0
    return {'lop': a['lop'], 'unscheduled': a['unscheduled'], 'missing': max(0, past - a['rows'])}


def changes_waiting(company_id: str, ids, p: dict) -> int:
    """Hand-entered attendance (manual punches, uploads) past the daily limits that waits for a second HR user
   and touches one of the run's employees on a day it pays. It reaches attendance, and pay, only once
    approved."""
    lo, hi, people = str(p['start_ad']), str(p['end_ad']), {str(i) for i in ids}
    n = 0
    for summary in (AttendanceChangeRequest.objects.for_company(company_id)
                    .filter(status=AttendanceChangeRequest.Status.PENDING).values_list('summary', flat=True)):
        summary = summary if isinstance(summary, dict) else {}
        if people & {str(e) for e in summary.get('employeeIds') or []} and any(lo <= str(d) <= hi for d in summary.get('dates') or []):
            n += 1
    return n


def late_ot_slips(qs, before: str):
    """Approved slips dated before `before` that a locked regular run of their month did not pay (approved too late
    for it). Slips of a month for which Hajiri ran no regular payroll (payroll outside Hajiri, or before it started)
    are not picked up, so the rule never pays out old history in one go."""
    ran = PayrollRun.objects.filter(company_id=OuterRef('employee__company_id'), run_type=RunType.REGULAR, locked_at__isnull=False,
                                    period__start_ad__lte=OuterRef('local_date'), period__end_ad__gte=OuterRef('local_date'))
    return qs.annotate(month_was_paid=Exists(ran)).filter(local_date__lt=before, month_was_paid=True)


def payable_ot_slips(employee_id: str, from_: str, to: str, eligible: bool, *, night: bool) -> list[dict]:
    """
    Overtime a run pays: approved slips not paid yet of the days paid, plus slips of earlier months approved after
    those months' runs were calculated (paid by the next run instead of being lost; see late_ot_slips). The run's lock
    marks exactly these slips as posted. For an employee who is not OT-eligible nothing is paid; their approved slips
    of the days paid are recorded as handled, as before. With `night` (night_premium_on), each slip carries the night
    minutes and premium rate attendance recorded for its day.
    """
    approved = OtSlip.objects.filter(employee_id=employee_id, status=OtSlip.Status.APPROVED, approved_min__gt=0)
    ids = set(approved.filter(local_date__range=(from_, to)).values_list('id', flat=True))
    if eligible:
        ids |= set(late_ot_slips(approved, from_).values_list('id', flat=True))
    out = []
    for i, m, t, d, ot in (approved.filter(pk__in=ids).order_by('local_date')
                           .values_list('id', 'approved_min', 'day_type', 'local_date', 'attendance_day__ot')):
        slip = {'id': str(i), 'min': m, 'dayType': t, 'date': iso(d)}
        minutes, rate = _night_ot(ot, m) if night else (0, None)
        if minutes:
            slip.update(nightMin=minutes, nightRate=rate)
        out.append(slip)
    return out


def night_premium_on(company_id: str) -> bool:
    """Whether the company pays the night premium: its attendance policy has the night window on with a rate above 0
    when the run is calculated. Only then does a run pay the night minutes, at the rate attendance recorded for each
    day; a rate of 0 or the window off in Settings > Attendance leaves the premium unpaid in every run calculated
    afterwards, including on overtime approved earlier (an approved slip keeps the day version it was approved from,
    which a recalculation of attendance never changes)."""
    from hajiri.attendance.repo import attendance_policy
    from hajiri.attendance.service import policy_from_settings
    ot = policy_from_settings(attendance_policy(company_id)).ot
    return bool(ot.night_window_enabled) and ot.night_premium_rate > 0


def _night_ot(ot, approved_min: int) -> tuple[int, str | None]:
    """The night overtime of one slip: the night-window minutes attendance recorded for the day (only when the
    company's night window is on, with the premium rate then in force), at most the approved overtime minutes, so the
    premium is never paid on more minutes than the overtime paid."""
    if not isinstance(ot, dict):
        return 0, None
    try:
        minutes, rate = int(ot.get('nightMinutes') or 0), D(str(ot.get('nightPremiumRate') or 0))
    except (TypeError, ValueError, ArithmeticError):
        return 0, None
    if minutes <= 0 or not rate > 0:
        return 0, None
    return min(minutes, approved_min), to_fixed(rate, 4)


def ot_split(slips: list[dict]) -> dict:
    """Engine inputs for overtime by day type and the night premium, only where they change something: all-working
    overtime without a night premium is paid as before."""
    out: dict[str, Any] = {}
    by_type: dict[str, int] = {}
    for sl in slips:
        by_type[sl['dayType']] = by_type.get(sl['dayType'], 0) + int(sl['min'])
    if any(t != 'working' and n > 0 for t, n in by_type.items()):
        out['otMinutesByDayType'] = by_type
    night = [{'minutes': int(sl['nightMin']), 'rate': sl['nightRate']} for sl in slips if sl.get('nightMin')]
    if night:
        out['nightOt'] = night
    return out


def _loans(employee_id: str, bs_year: int, bs_month: int) -> list[dict]:
    paid = sum_of(LoanInstallment.objects.filter(loan_id=OuterRef('pk')), 'amount', group='loan_id')
    loans = (Loan.objects.filter(tuple_at_most('start_', bs_year, bs_month), employee_id=employee_id, status=Loan.Status.ACTIVE)
             .annotate(paid=paid).order_by('created_at', 'id').values('id', 'emi', 'principal', 'kind', 'paid'))
    out = [{'id': str(ln['id']), 'emi': str(ln['emi']), 'remaining': fx(D(ln['principal']) - D(ln['paid'])), 'kind': ln['kind']}
           for ln in loans]
    return [ln for ln in out if D(ln['remaining']) > 0]


def _inputs(run_id: str, employee_id: str) -> list[dict]:
    out = []
    for i in (PayrollInput.objects.filter(run_id=run_id, employee_id=employee_id).order_by('created_at', 'id')
              .values('component_code', 'amount', 'note')):
        item = {'code': i['component_code'], 'amount': str(i['amount'])}
        if i['note']:
            item['note'] = i['note']
        out.append(item)
    return out


def _recurring_reference(employee_id: str, fy_start_ad: str, last_start_ad: str) -> dict | None:
    """The tax figures of the latest locked regular payslip this year (one-off runs project from them)."""
    t = (in_fiscal_window(locked_payslips().filter(employee_id=employee_id, run__run_type=RunType.REGULAR), fy_start_ad, last_start_ad)
         .order_by('-run__period__start_ad', '-run__locked_at').values_list('inputs_snapshot__result__tax', flat=True).first())
    if t and t.get('recurringTaxable'):
        return {'taxable': t['recurringTaxable'], 'retirement': t.get('recurringRetirement') or '0'}
    return None


def _festival_context(emp: dict, run_fy, settled_fy, run_id: str, settled_start: str) -> tuple[bool, int] | None:
    """A settlement paid in a later fiscal year than the exit: the festival allowance entitlement belongs to the year the
    employee left in (paid already that year? months of service in that year)."""
    if settled_fy.start_year == run_fy.start_year:
        return None
    y = year_to_date(emp['id'], settled_fy.start_ad, settled_start, exclude_run=run_id)
    ob = opening_balance(emp['id'], settled_fy.start_year)
    paid = bool(y['festival'] or (ob and ob['festival_paid']))
    service_from = emp['join_date'] if emp['join_date'] and emp['join_date'] > settled_fy.start_ad else settled_fy.start_ad
    service_to = emp['exit_date'] if emp['exit_date'] and emp['exit_date'] < settled_fy.end_ad else settled_fy.end_ad
    months = (12 if service_from == settled_fy.start_ad and service_to == settled_fy.end_ad
              else min(12, max(1, months_between(service_from, service_to))))
    return paid, months


def _compute(company_id: str, run: dict, actor_id: str, pf: dict) -> dict:
    from hajiri.attendance_tools.services import penalty_unpaid_days
    from hajiri.expenses.payroll import claim_payouts, release_run_payouts, with_payout_components

    run_id = run['id']
    p = get_period(company_id, run['period_id'])
    # The days paid: the month of the exit for a final settlement (it may be before the run's period), the run's own
    # period otherwise. Tax, year-to-date, loans and statutory rules follow the run's period (when the pay is made).
    pp = pay_period(company_id, run, p)
    pp_label = f"{bs_month_name(pp['bs_year'], pp['bs_month'])} {pp['bs_year']}"
    policy = payroll_policy(company_id)
    night_on = night_premium_on(company_id)
    rules, rule_ids = resolve_rules(p['end_ad'])
    fy = fiscal_year_of(ad_to_bs(p['start_ad']))
    settled_fy = fiscal_year_of(ad_to_bs(pp['start_ad']))
    month_index = ((p['bs_month'] - 4 + 12) % 12) + 1
    emps = active_employees(company_id, pp, run)
    # Shift and night allowances of the days paid, and where each person worked.
    from hajiri.workforce import allowances
    alw_rules = (allowances.rules_in_force(company_id, date.fromisoformat(pp['start_ad']), date.fromisoformat(pp['end_ad']))
                 if run['run_type'] in OT_RUNS else [])
    placed = run_placements(company_id, emps, pp['end_ad'])
    prev = previous_nets(company_id, run)

    results: list[dict] = []
    cache: dict[str, list[dict]] = {}
    is_final = run['run_type'] == RunType.FINAL_SETTLEMENT
    festival = is_festival_run(run)

    PayslipLine.objects.filter(payslip__run_id=run_id).delete()
    Payslip.objects.filter(run_id=run_id).delete()
    release_run_payouts(run_id)
    release_run_claims(run_id)
    with localcontext(ENGINE_CONTEXT):
        for emp in emps:
            if not emp['assignment']:
                continue
            sv = str(emp['assignment']['structure_version_id'])
            components = cache.get(sv)
            if components is None:
                components = components_for(company_id, sv)
                cache[sv] = components
            # Employment window inside the days paid.
            from_ = emp['join_date'] if emp['join_date'] and emp['join_date'] > pp['start_ad'] else pp['start_ad']
            to = emp['exit_date'] if emp['exit_date'] and emp['exit_date'] < pp['end_ad'] else pp['end_ad']
            employed_days = _days_between(from_, to) + 1
            # Only regular and final-settlement runs carry the salary itself; every other run type pays one-time lines
            # only. A final settlement whose month a locked regular run already paid carries the settlement items only,
            # so the same days are never paid twice.
            paid_by = settlement.regular_payslip(company_id, emp['id'], pp['id']) if is_final else None
            carries_salary = run['run_type'] == RunType.REGULAR or (is_final and not paid_by)
            att = _attendance(emp['id'], from_, to)
            # Unpaid days from an applied late-arrival penalty for this BS month count as loss of pay on the salary run.
            penalty = D(str(penalty_unpaid_days(emp['id'], pp['bs_year'], pp['bs_month']))) if carries_salary else D(0)
            # Working days nothing scheduled are unpaid only where the company decided so; 'paid', and an
            # 'undecided' that HR overrode at pre-flight, pay them as before.
            unscheduled = att['unscheduled'] if carries_salary else 0
            missing = att['missing'] if carries_salary else 0
            unscheduled_lop = D(unscheduled) if policy['unscheduledDays'] == 'unpaid' else D(0)
            lop = D(att['lop'] or 0) + penalty + unscheduled_lop
            paid_days = D(employed_days) - lop
            ot_slips = (payable_ot_slips(emp['id'], from_, to, bool(emp['ot_eligible']), night=night_on)
                        if run['run_type'] in OT_RUNS else [])
            ot_hours = to_dp(D(sum(s['min'] for s in ot_slips)) / D(60), 2)

            # Year-to-date from every LOCKED payslip of this fiscal year, including other runs of the same period.
            y = year_to_date(emp['id'], fy.start_ad, p['start_ad'], exclude_run=run_id)
            # Income and tax from before Hajiri ran this employee's payroll this fiscal year.
            ob = opening_balance(emp['id'], fy.start_year)
            if ob:
                y['taxable'] = fx(D(y['taxable']) + D(ob['taxable']))
                y['tds'] = fx(D(y['tds']) + D(ob['tds_paid']))
                y['gross'] = fx(D(y['gross']) + D(ob['gross']))
                y['ee'] = fx(D(y['ee']) + D(ob['retirement_employee']))
                y['er'] = fx(D(y['er']) + D(ob['retirement_employer']))
                y['festival'] = bool(y['festival'] or ob['festival_paid'])
            # One-off runs have no salary lines, so the projection borrows the latest locked regular payslip's recurring figures.
            recurring_override = None if carries_salary else _recurring_reference(emp['id'], fy.start_ad, p['start_ad'])
            dcl = verified_declaration(emp['id'], fy.start_year)
            loan_inputs = _loans(emp['id'], p['bs_year'], p['bs_month'])
            inputs = _inputs(run_id, emp['id'])
            # Approved expense claims and travel settlements: paid (or recovered) once, as non-taxable one-time lines.
            payouts = claim_payouts(company_id, run_id, run['run_type'], emp['id'])
            if payouts:
                inputs.extend(payouts)
                components = with_payout_components(company_id, components, payouts)
            # Pay held in an earlier run and released through this one: paid once, not taxed again.
            releases = claim_releases(company_id, run_id, run['run_type'], emp['id'])
            if releases:
                inputs.extend(releases)
                components = with_release_component(company_id, components)

            # Festival allowance proration (Sec 37(3)): months of service inside the fiscal year.
            service_from = emp['join_date'] if emp['join_date'] and emp['join_date'] > fy.start_ad else fy.start_ad
            service_to = emp['exit_date'] if emp['exit_date'] and emp['exit_date'] < fy.end_ad else fy.end_ad
            extras: dict[str, Any] = {
                'monthsOfServiceInFy': 12 if service_from == fy.start_ad and service_to == fy.end_ad
                else min(12, max(1, months_between(service_from, service_to))),
            }
            if recurring_override:
                extras['recurringOverride'] = recurring_override
            base = emp['assignment']['base_amounts']
            if festival:
                # Once a year, on the monthly basic in force; wage earners are paid it by hand (pre-flight lists them).
                if y['festival'] or (emp['assignment'].get('wage_basis') or 'monthly') != 'monthly' or base.get('BASIC') is None:
                    continue
                extras['forceFestivalAllowance'] = True
                extras['settlementBasic'] = fx(base['BASIC'])
            balances: list[dict] = []
            if is_final:
                # Encashable leave per type at the time of calculation; the lock debits exactly these days (net of any
                # overdrawn type, as the amount paid is).
                balances = settlement.leave_balances(emp['id'])
                enc = D(0)
                for b_ in balances:
                    enc = enc + D(b_['days'])
                extras['isFinalSettlement'] = True
                extras['recoverLoansInFull'] = True
                extras['deductFullTaxNow'] = True
                extras['leaveEncashDays'] = fx(enc)
                if policy['encashmentDivisor'] == 'bs_days':
                    extras['leaveEncashDivisor'] = pp['days']
                else:
                    n = _setting_number(policy['encashmentDivisor'])
                    extras['leaveEncashDivisor'] = (int(n) if float(n).is_integer() else n) if n and not math.isnan(n) else pp['days']
                festival_paid = bool(y['festival'])
                other_year = _festival_context(emp, fy, settled_fy, run_id, pp['start_ad'])
                if other_year:
                    festival_paid, extras['monthsOfServiceInFy'] = other_year
                extras['forceFestivalAllowance'] = not festival_paid
                if not carries_salary and base.get('BASIC') is not None:
                    extras['settlementBasic'] = fx(base['BASIC'])
                notice = run['params'].get('noticePay')
                if isinstance(notice, str) and not D(notice).is_zero():
                    inputs.append({'code': 'NOTICE_PAY', 'amount': fx(notice)} if D(notice) > 0
                                  else {'code': 'NOTICE_DEDUCTION', 'amount': fx(abs(D(notice)))})
            # Segments are clipped to the employment window so a joiner's single assignment is not diluted.
            segs = []
            for sg in emp['segments'] or []:
                start = sg['from'] if sg['from'] > from_ else from_
                end_excl = _add_days(sg['from'], sg['days'])
                stop = end_excl if end_excl <= to else _add_days(to, 1)
                days = max(0, _days_between(start, stop))
                if days > 0:
                    segs.append({**sg, 'from': start, 'days': days})
            revised = carries_salary and len(segs) > 1
            base_amounts = {} if not carries_salary else blend_segments(segs) if revised else base
            if revised and base.get('BASIC') is not None:
                extras['lastBasic'] = fx(base['BASIC'])
            # A daily or hourly wage: the days or hours paid. A settlement carrying no
            # salary days still pays late overtime at the wage's hourly rate.
            if carries_salary and mixed_wage(segs):
                raise ConflictError(f"{emp['emp_code']}: the salary changes to, from or within a daily or hourly wage inside "
                                    f'{pp_label}. Start the new salary on the first day of a period, or pay the difference '
                                    'as a one-time input')
            wage_basis = emp['assignment'].get('wage_basis') or 'monthly'
            wage_in = None
            if wage_basis != 'monthly' and (carries_salary or is_final):
                units = wage_units(emp['id'], wage_basis, from_, to, paid_days, policy) if carries_salary else D(0)
                wage_in = {'basis': wage_basis, 'rate': emp['assignment']['wage_rate'], 'units': to_fixed(units, 2),
                           'hoursPerDay': policy['dailyWageHours']}
            alw = None
            if carries_salary and alw_rules:
                hourly_wage, day_wage = wage_rates(emp['assignment'], base_amounts, policy)
                # Minutes the run pays the overtime night premium on earn no night allowance as well.
                night_ot = ({s['date']: int(s['nightMin']) for s in ot_slips if s.get('nightMin')}
                            if emp['ot_eligible'] else {})
                alw = allowances.for_payslip(company_id, alw_rules, emp['id'], from_, to, hourly=hourly_wage, day=day_wage,
                                             night_ot=night_ot, components=components)
                if alw:
                    inputs.extend(alw['inputs'])
                    components = alw['components']
            employee = {'id': emp['id'], 'code': emp['emp_code'], 'nameEn': emp['name_en'], 'nameNe': emp['name_ne'], 'gender': emp['gender'],
                        'maritalStatus': emp['marital_status'], 'isResident': emp['is_resident'], 'regime': emp['regime'],
                        'remoteAreaClass': emp['remote_area_class'], 'disability': emp['disability'], 'otEligible': emp['ot_eligible'],
                        'festivalMonth': emp['festival_month']}
            ot_text = to_fixed(ot_hours, 2) if run['run_type'] in OT_RUNS else '0'
            if carries_salary:
                # employedDays lets the engine prorate a joiner's or leaver's month correctly on the 26-day basis;
                # payslips locked before it was passed keep their recorded input.
                attendance = {'paidDays': to_fixed(paid_days, 2), 'lopDays': to_fixed(lop, 2), 'otHours': ot_text,
                              'employedDays': to_fixed(D(employed_days), 2), **ot_split(ot_slips)}
            elif is_final:
                # Settlement items only: no salary days (the regular run paid them), late overtime still paid.
                attendance = {'paidDays': '0', 'lopDays': '0', 'otHours': ot_text, **ot_split(ot_slips)}
            else:
                attendance = {'paidDays': str(p['days']), 'lopDays': '0', 'otHours': '0'}
            input_: dict[str, Any] = {
                'employee': employee,
                'period': {'bsYear': pp['bs_year'], 'bsMonth': pp['bs_month'], 'daysInMonth': pp['days'], 'fiscalYearStart': fy.start_year,
                           'monthIndexInFy': month_index},
                'components': components, 'baseAmounts': base_amounts, 'inputs': inputs,
                'attendance': attendance,
                'ytd': {'taxable': y['taxable'], 'tdsPaid': y['tds'], 'retirementEmployee': y['ee'], 'retirementEmployer': y['er'],
                        'festivalPaid': bool(y['festival'])},
                'declaration': {'lifePremium': (dcl or {}).get('life_premium') or '0', 'healthPremium': (dcl or {}).get('health_premium') or '0',
                                # CIT is a monthly contribution: a settlement after the regular run paid the month takes none.
                                'citMonthly': '0' if is_final and not carries_salary else effective_cit(dcl, month_index),
                                'medicalCost': (dcl or {}).get('medical_cost') or '0',
                                'otherRetirementAnnual': (dcl or {}).get('other_retirement_annual') or '0',
                                'donation': (dcl or {}).get('donation') or '0'},
                'loans': loan_inputs if run['run_type'] == RunType.REGULAR or is_final else [], 'rules': rules, 'policy': dict(policy),
                'extras': extras,
            }
            if wage_in:
                input_['wage'] = wage_in
            if not carries_salary and run['run_type'] not in (RunType.ARREARS, RunType.BONUS) and not is_final and not festival and not inputs:
                continue  # nothing to pay in a one-off run
            arrears = None
            if run['run_type'] == RunType.ARREARS:
                arrears = arrears_for(company_id, run, emp)
                if not arrears:
                    continue
                input_['inputs'] = arrears['inputs']
                # Statutory shares follow the basic pay inside the arrears; an overpayment recovered does not reverse
                # contributions already deposited (that is settled with the fund).
                if arrears['basic'] > 0:
                    extras['arrearsBasic'] = to_fixed(arrears['basic'], 2)
            if run['run_type'] == RunType.BONUS:
                bonus = (run['params'].get('bonusByEmployee') or {}).get(emp['id'])
                if not bonus or not D(bonus) > 0:
                    continue
                input_['inputs'] = [{'code': 'BONUS', 'amount': fx(bonus), 'note': 'Bonus Act 2030'}]
            result = compute_payslip(input_)
            if alw:
                paid_as = {i['code'] for i in alw['inputs']}
                result['explain'] = [e for e in result['explain'] if e['code'] not in paid_as] + alw['explain']
            if revised:
                parts = '; '.join(f"{', '.join(f'{c} {v}' for c, v in sg['base_amounts'].items())} for {sg['days']} days from {sg['from']}" for sg in segs)
                result['explain'].insert(0, {'code': 'SALARY_REVISION',
                                             'text': f'Salary changed during the period; base amounts are day-weighted: {parts}'})
            if arrears:
                for i, d_ in enumerate(arrears['detail']):
                    result['explain'].insert(i, {'code': 'ARREARS', 'text': d_['text']})
            if unscheduled:
                how = {'unpaid': 'are not paid (company setting, Settings > Payroll)',
                       'paid': 'are paid as worked (company setting, Settings > Payroll)'}.get(
                    policy['unscheduledDays'], 'are paid as worked: pre-flight was overridden before the company decided how '
                                               'such days are paid')
                result['explain'].insert(0, {'code': 'UNSCHEDULED',
                                             'text': f'{completeness.plural(unscheduled, "working day")} with no shift, roster '
                                                     f'or shift assignment {how}'})
            if missing:
                result['explain'].insert(0, {'code': 'MISSING_ATTENDANCE',
                                             'text': f'{completeness.plural(missing)} without an attendance record are paid as '
                                                     'worked (pre-flight was overridden)'})
            if is_final:
                if paid_by:
                    text = (f'The locked regular run of {pp_label} already paid the salary up to the exit on {emp["exit_date"]}; '
                            'this payslip carries the settlement items only')
                elif pp['id'] != p['id']:
                    text = f'Final settlement for the exit on {emp["exit_date"]}: salary for {employed_days} day(s) of {pp_label}'
                else:
                    text = None
                if text:
                    result['explain'].insert(0, {'code': 'SETTLEMENT', 'text': text})
            flags = list(result['flags'])
            if revised:
                flags.append('SalaryRevised')
            if is_final and paid_by:
                flags.append('SettlementItemsOnly')
            if unscheduled:
                flags.append('UnscheduledDays')
            if missing:
                flags.append('MissingAttendance')
            if any(s['date'] < from_ for s in ot_slips) and emp['ot_eligible']:
                flags.append('LateOvertime')
            prev_net = prev.get(emp['id'])
            if run['run_type'] == RunType.REGULAR:
                if prev_net is None:
                    flags.append('FirstPayslip')
                elif D(prev_net) > 0 and abs(D(result['net']) - D(prev_net)) / D(prev_net) > D('0.10'):
                    flags.append('NetChangedOver10Pct')
                if paid_days <= 0:
                    flags.append('ZeroAttendance')
                if ot_hours > 20:
                    flags.append('HighOvertime')
            if not carries_salary and not recurring_override:
                flags.append('NoRecurringReference')
            if emp['exit_date'] and emp['exit_date'] <= pp['end_ad']:
                flags.append('LastMonth')
            snapshot: dict[str, Any] = {
                'input': input_, 'result': {'tax': result['tax'], 'ssfAllocation': result['ssfAllocation'],
                                            'loanInstallments': result['loanInstallments'], 'payableFraction': result['payableFraction']}}
            if run['run_type'] in OT_RUNS:
                # Exactly the overtime this payslip pays; the lock marks these slips (and only these) as posted.
                snapshot['otSlips'] = ot_slips
            if alw:
                snapshot['allowances'] = alw['detail']
            if emp['id'] in placed:
                snapshot['placement'] = placed[emp['id']]
            if is_final:
                snapshot['settlement'] = {'periodId': pp['id'], 'exitDate': emp['exit_date'], 'salaryCarried': carries_salary,
                                          **({'paidByRunId': str(paid_by['run_id'])} if paid_by else {})}
                snapshot['encashment'] = balances
            if arrears:
                snapshot['arrears'] = [{k: v for k, v in d_.items() if k != 'text'} for d_ in arrears['detail']]
            if unscheduled or missing:
                snapshot['days'] = {'unscheduled': unscheduled, 'unscheduledPolicy': policy['unscheduledDays'],
                                    'unscheduledDeducted': to_fixed(unscheduled_lop, 2), 'missing': missing}
            ytd = {'gross': fx(D(y['gross']) + D(result['gross'])), 'taxable': fx(D(y['taxable']) + D(result['taxable'])),
                   'tds': fx(D(y['tds']) + D(result['tds'])), 'statutory': fx(D(y['ee']) + D(result['employeeStatutory']))}
            ps = Payslip.objects.create(
                run_id=run_id, employee_id=emp['id'], inputs_snapshot=snapshot, rule_version_ids=rule_ids,
                bs_days_in_month=pp['days'], paid_days=result['paidDays'], lop_days=result['lopDays'], ot_hours=result['otHours'],
                gross=result['gross'], taxable=result['taxable'], tds=result['tds'], employee_statutory=result['employeeStatutory'],
                employer_statutory=result['employerStatutory'], total_deductions=result['totalDeductions'], net=result['net'],
                ytd=ytd, explain=result['explain'], flags=list(dict.fromkeys(flags)))
            PayslipLine.objects.bulk_create([
                PayslipLine(payslip=ps, component_code=ln['code'], type=ln['type'], name_en=ln['nameEn'], name_ne=ln['nameNe'],
                            amount=ln['amount'], basis=ln['basis'], sort_order=ln['sortOrder']) for ln in result['lines']])
            results.append({'emp': emp, 'result': result, 'payslip_id': str(ps.pk)})

        def total(k: str) -> str:
            t = D(0)
            for r in results:
                t = t + D(r['result'][k])
            return to_fixed(t, 2)
        totals = {'headcount': str(len(results)), 'gross': total('gross'), 'net': total('net'), 'tds': total('tds'),
                  'employeeStatutory': total('employeeStatutory'), 'employerStatutory': total('employerStatutory')}
        prev_total = D(0)
        for n in prev.values():
            prev_total = prev_total + D(n)
        variance = {
            'flagged': len([r for r in results if r['result']['flags'] or prev.get(r['emp']['id']) is None]),
            'previousNet': to_fixed(prev_total, 2),
            'byEmployee': [{'employeeId': r['emp']['id'], 'empCode': r['emp']['emp_code'], 'net': r['result']['net'],
                            'previousNet': prev.get(r['emp']['id']), 'flags': r['result']['flags']} for r in results],
        }
    # Conditional: a run approved or locked by someone else meanwhile is never put back to computed.
    done = runs(company_id).filter(pk=run_id, status__in=COMPUTABLE).update(
        status=RunStatus.COMPUTED, computed_at=Now(), preflight=pf, totals=totals, variance=variance,
        maker_id=Coalesce(F('maker_id'), Value(actor_id, output_field=UUIDField()), output_field=UUIDField()))
    if not done:
        raise ConflictError('the run changed while it was being calculated; reload it')
    sync_run_holds(run_id)
    audit('compute', 'payroll_run', actor_id=actor_id, row_id=run_id, after=totals)
    return {'payslips': len(results), 'totals': totals, 'variance': variance}


def previous_regular_run(company_id: str, run: dict):
    """The locked regular runs of the latest month before this run's period (other than this run)."""
    cur = periods(company_id).filter(pk=run['period_id']).values('bs_year', 'bs_month').first()
    locked = runs(company_id).filter(run_type=RunType.REGULAR, locked_at__isnull=False).exclude(pk=run['id'])
    if not cur:
        return locked.none()
    prev = (locked.filter(tuple_before('period__', cur['bs_year'], cur['bs_month']))
            .order_by('-period__bs_year', '-period__bs_month').values('period__bs_year', 'period__bs_month').first())
    if not prev:
        return locked.none()
    return locked.filter(period__bs_year=prev['period__bs_year'], period__bs_month=prev['period__bs_month'])


def previous_nets(company_id: str, run: dict) -> dict[str, str]:
    slips = Payslip.objects.filter(run__in=previous_regular_run(company_id, run)).values_list('employee_id', 'net')
    return {str(e): str(n) for e, n in slips}


# ---------------------------------------------------------------- arrears

ARREARS_SOURCES = (RunType.REGULAR, RunType.FINAL_SETTLEMENT)


def referenced_run_ids(run: dict) -> list[str]:
    """The locked runs an arrears run corrects: params.referencesRunIds when given (several months), else the single
    references_run_id."""
    many = run['params'].get('referencesRunIds')
    if isinstance(many, list) and many:
        return [str(i) for i in many]
    return [str(run['references_run_id'])] if run.get('references_run_id') else []


def referenced_payslip(ref_run_id: str, employee_id: str) -> dict | None:
    """What a locked run paid the employee: earnings without rounding, the basic line, the engine input it used and
    the days it paid (the settled period of a final settlement)."""
    earnings = PayslipLine.objects.filter(payslip_id=OuterRef('pk'), type=PayslipLine.Type.EARNING).exclude(component_code='ROUNDING')
    basic = PayslipLine.objects.filter(payslip_id=OuterRef('pk'), component_code='BASIC')
    row = (Payslip.objects.filter(run_id=ref_run_id, employee_id=employee_id, run__locked_at__isnull=False)
           .annotate(earned=sum_of(earnings, 'amount', group='payslip_id'), basic=sum_of(basic, 'amount', group='payslip_id'))
           .values('earned', 'basic', 'inputs_snapshot', 'run__period_id', 'run__company_id').first())
    if not row:
        return None
    snap = row['inputs_snapshot'] or {}
    period_id = ((snap.get('settlement') or {}).get('periodId')) or str(row['run__period_id'])
    p = get_period(str(row['run__company_id']), period_id)
    return {'runId': str(ref_run_id), 'gross': str(row['earned']), 'basic': str(row['basic']), 'input': snap.get('input') or {},
            'period': p, 'salaryCarried': (snap.get('settlement') or {}).get('salaryCarried', True)}


def assignment_segments(employee_id: str, start_ad: str, end_ad: str, join: str | None, exit_: str | None):
    """The salary assignments in force (now) for the employee's days in [start, end], by effective date."""
    lo = join if join and join > start_ad else start_ad
    hi = exit_ if exit_ and exit_ < end_ad else end_ad
    if lo > hi:
        return None, []
    a, b = date.fromisoformat(lo), date.fromisoformat(hi)
    rows = list(SalaryAssignment.objects.filter(employee_id=employee_id, valid__overlap=DateRange(a, b, '[]')))
    pick, segs = _window_segments(rows, a, b)
    return pick, [sg for sg in (segs or []) if sg['days'] > 0]


def _earned(result: dict) -> tuple[Decimal, Decimal]:
    gross, basic = D(0), D(0)
    for ln in result['lines']:
        if ln['type'] == 'earning' and ln['code'] != 'ROUNDING':
            gross = gross + D(ln['amount'])
        if ln['code'] == 'BASIC':
            basic = basic + D(ln['amount'])
    return gross, basic


def arrears_for(company_id: str, run: dict, emp: dict) -> dict | None:
    """
    Arrears of one employee: for each referenced locked run, the pay as if the salary assignments in force for that
    period now had applied (day-weighted by their effective dates, with the run's own attendance, inputs, rules and
    policy) less what was paid. The difference may be negative (an overpayment recovered). Returns the ARREARS inputs,
    the basic-pay part of the difference (statutory shares are due on it) and an explanation per month.
    """
    inputs, detail, basic_diff = [], [], D(0)
    for ref_id in referenced_run_ids(run):
        ref = referenced_payslip(ref_id, emp['id'])
        if not ref or not ref['salaryCarried'] or not ref['input']:
            continue
        rp = ref['period']
        pick, segs = assignment_segments(emp['id'], rp['start_ad'], rp['end_ad'], emp['join_date'], emp['exit_date'])
        if not pick:
            continue
        ri = ref['input']
        # A daily or hourly wage is paid again at the rate in force now on the days or hours paid then; a change of
        # basis (or within the month) is not worked out here: pay it as a one-time input.
        basis = pick.get('wage_basis') or 'monthly'
        recorded = ri.get('wage')
        if mixed_wage(segs) or (basis != 'monthly') != bool(recorded) or (recorded and recorded['basis'] != basis):
            continue
        wage = {'wage': {**recorded, 'rate': pick['wage_rate']}} if recorded else {}
        base = blend_segments(segs) if len(segs) > 1 else pick['base_amounts']
        comps = components_for(company_id, pick['structure_version_id'])
        have = {c['code'] for c in comps}
        comps = [*comps, *[c for c in ri.get('components') or [] if c['code'] not in have]]
        extras = {k: v for k, v in (ri.get('extras') or {}).items() if k not in ('recurringOverride', 'arrearsBasic', 'lastBasic')}
        if len(segs) > 1 and pick['base_amounts'].get('BASIC') is not None:
            extras['lastBasic'] = fx(pick['base_amounts']['BASIC'])
        as_if = compute_payslip({**ri, 'components': comps, 'baseAmounts': base, 'loans': [], 'extras': extras, **wage})
        due, due_basic = _earned(as_if)
        diff = due - D(ref['gross'])
        if diff.is_zero():
            continue
        label = f"{bs_month_name(rp['bs_year'], rp['bs_month'])} {rp['bs_year']}"
        inputs.append({'code': 'ARREARS', 'amount': to_fixed(diff, 2), 'note': f'difference for {label} (run {ref_id})'})
        basic_diff = basic_diff + (due_basic - D(ref['basic']))
        parts = '; '.join(f"{', '.join(f'{c} {v}' for c, v in sg['base_amounts'].items())} for {sg['days']} days from {sg['from']}"
                          for sg in segs)
        detail.append({'runId': ref_id, 'periodId': rp['id'], 'paid': fx(ref['gross']), 'due': to_fixed(due, 2),
                       'difference': to_fixed(diff, 2), 'basicDifference': to_fixed(due_basic - D(ref['basic']), 2),
                       'text': f'{label}: paid {fx(ref["gross"])}, due {to_fixed(due, 2)} with the salary in force for that period '
                               f'({parts}); difference {to_fixed(diff, 2)}'})
    if not inputs:
        return None
    return {'inputs': inputs, 'basic': basic_diff, 'detail': detail}


def _arrears_checks(company_id: str, run: dict, blockers: list[dict], warnings: list[dict]) -> None:
    """Pre-flight of an arrears run: who has no salary assignment for a referenced period (no arrears for them)."""
    missing: list[str] = []
    for ref_id in referenced_run_ids(run):
        slips = Payslip.objects.filter(run_id=ref_id, run__company_id=company_id).values_list(
            'employee_id', 'employee__emp_code', 'employee__join_date', 'employee__exit_date', 'inputs_snapshot', 'run__period_id')
        only = run['params'].get('employeeIds')
        if isinstance(only, list):
            slips = slips.filter(employee_id__in=[as_uuid(i) for i in only])
        for eid, code, join, exit_, snap, period_id in slips:
            pid = ((snap or {}).get('settlement') or {}).get('periodId') or str(period_id)
            rp = get_period(company_id, pid)
            pick, _ = assignment_segments(str(eid), rp['start_ad'], rp['end_ad'], iso(join), iso(exit_))
            if not pick:
                missing.append(f"{code}: {bs_month_name(rp['bs_year'], rp['bs_month'])} {rp['bs_year']}")
    if missing:
        warnings.append({'code': 'arrears_no_assignment', 'count': len(missing), 'employees': missing,
                         'message': 'No salary assignment covers these employees in a referenced period; no arrears are worked out for them'})


# ---------------------------------------------------------------- lifecycle

@transaction.atomic
def review_run(company_id: str, run_id: str, actor_id: str, notes: str | None = None) -> None:
    run = get_run(company_id, run_id)
    if run['status'] != RunStatus.COMPUTED:
        raise ConflictError(f"run is {run['status']}; compute it first")
    runs(company_id).filter(pk=run['id']).update(status=RunStatus.REVIEWED, reviewed_at=Now(), maker_id=actor_id,
                                                 **({'notes': notes} if notes is not None else {}))
    audit('review', 'payroll_run', actor_id=actor_id, row_id=run['id'])


# Audit actions on a run that make someone one of its preparers (with review_run's maker_id). Reopening an approved run
# counts: whoever reopened it cannot also approve it again.
PREPARER_ACTIONS = ('create', 'compute', 'preflight_override', 'inputs', 'review', 'reopen')


def run_preparers(run: dict) -> set[str]:
    """Everyone who created, calculated, overrode the pre-flight check of, added inputs to or reviewed the run."""
    ids = {str(a) for a in AuditLog.objects.filter(table_name='payroll_run', row_id=str(run['id']), action__in=PREPARER_ACTIONS,
                                                   actor_id__isnull=False).values_list('actor_id', flat=True)}
    if run.get('maker_id'):
        ids.add(str(run['maker_id']))
    return ids


@transaction.atomic
def approve_run(company_id: str, run_id: str, approver_id: str, roles) -> dict:
    """
    HR sign-off: payroll is owned by HR, with no finance step. With payroll.policy.separateApprover on (the default)
    nobody who prepared the run (run_preparers) approves it; when no other HR user or administrator could,
    the refusal says how to unblock it. An administrator can switch the policy off, with a reason.
    """
    from hajiri.core.safeguards import no_one_else
    from hajiri.notifications.service import user_ids_with_role
    run = get_run(company_id, run_id)
    if run['status'] != RunStatus.REVIEWED:
        raise ConflictError(f"run is {run['status']}; review it first")
    if 'hr' not in roles and 'admin' not in roles:
        raise ForbiddenError('approval requires the HR role')
    policy = payroll_policy(company_id)
    preparers = run_preparers(run) if policy['separateApprover'] else set()
    if str(approver_id) in preparers:
        if not [u for u in user_ids_with_role(company_id, 'hr') if u not in preparers]:
            raise ConflictError(no_one_else('separateApprover', 'approve this pay run (everyone with the HR role prepared it)'))
        raise ForbiddenError('a different HR user must approve this run: you created, calculated, reviewed or added inputs to it')
    payload = json.dumps({'runId': run['id'], 'totals': run['totals'], 'approverId': approver_id, 'at': iso_ms(datetime.now(timezone.utc))},
                         separators=(',', ':'), ensure_ascii=False)
    signature = sign_approval('payroll_run', payload)       # A key held outside the database
    runs(company_id).filter(pk=run['id']).update(status=RunStatus.APPROVED, approved_at=Now(), checker_id=approver_id,
                                                 approval_signature=signature)
    audit('approve', 'payroll_run', actor_id=approver_id, row_id=run['id'], after={'signature': signature, 'payload': payload})
    return {'signature': signature, 'approved': True}


# ---------------------------------------------------------------- corrections before lock, and after
#
# A locked run never changes (database triggers; locked payslips are the record of what was paid). Before the lock a
# run can be sent back (rejected at approval, reopened after approval) or cancelled, always with a reason and an audit
# entry. After the lock, corrections go through a supplementary or arrears run, whose lines may be negative.

CANCELLABLE = (RunStatus.DRAFT, RunStatus.PREFLIGHT_FAILED, RunStatus.COMPUTED, RunStatus.REVIEWED, RunStatus.APPROVED)


def _locked_row(company_id: str, run_id: str) -> dict:
    """The run, with its row locked for the rest of the transaction (two people acting at once queue up)."""
    r = runs(company_id).select_for_update().filter(pk=as_uuid(run_id)).values().first()
    if not r:
        raise NotFoundError('payroll run not found')
    return _run(r)


def _require_hr(roles, what: str) -> None:
    if 'hr' not in roles and 'admin' not in roles:
        raise ForbiddenError(f'{what} requires the HR role')


def _not_a_preparer(company_id: str, run: dict, actor_id: str, what: str) -> None:
    """With separate approval on (the default), the checker's actions are not open to the run's preparers."""
    from hajiri.core.safeguards import no_one_else
    from hajiri.notifications.service import user_ids_with_role
    if not payroll_policy(company_id)['separateApprover']:
        return
    preparers = run_preparers(run)
    if str(actor_id) in preparers:
        if not [u for u in user_ids_with_role(company_id, 'hr') if u not in preparers]:
            raise ConflictError(no_one_else('separateApprover', f'{what} (everyone with the HR role prepared this run)'))
        raise ForbiddenError(f'a different HR user must {what}: you created, calculated, reviewed, reopened or added inputs to this run')


@transaction.atomic
def reject_run(company_id: str, run_id: str, actor_id: str, roles, reason: str) -> dict:
    """The approver sends a reviewed run back to the preparers (status computed), with the reason."""
    _require_hr(roles, 'rejecting a pay run')
    run = _locked_row(company_id, run_id)
    if run['status'] != RunStatus.REVIEWED:
        raise ConflictError(f"run is {run['status']}; only a reviewed run waiting for approval can be rejected")
    _not_a_preparer(company_id, run, actor_id, 'reject this pay run')
    rejection = {'reason': reason, 'by': str(actor_id), 'at': iso_ms(datetime.now(timezone.utc))}
    runs(company_id).filter(pk=run['id'], status=RunStatus.REVIEWED).update(
        status=RunStatus.COMPUTED, reviewed_at=None, params={**run['params'], 'rejection': rejection})
    audit('reject', 'payroll_run', actor_id=actor_id, row_id=run['id'], before={'status': run['status']}, after={'reason': reason})
    return {'status': RunStatus.COMPUTED}


@transaction.atomic
def reopen_run(company_id: str, run_id: str, actor_id: str, roles, reason: str) -> dict:
    """An approved run that is not locked goes back to computed so it can be corrected; the approval is withdrawn and
    the run needs approving again (by someone other than the person who reopened it, with separate approval on)."""
    _require_hr(roles, 'reopening a pay run')
    run = _locked_row(company_id, run_id)
    if run['locked_at'] or run['status'] != RunStatus.APPROVED:
        raise ConflictError(f"run is {run['status']}; only an approved run that is not locked can be reopened"
                            + (' (correct a locked run with a supplementary or arrears run)' if run['locked_at'] else ''))
    runs(company_id).filter(pk=run['id'], status=RunStatus.APPROVED, locked_at__isnull=True).update(
        status=RunStatus.COMPUTED, approved_at=None, checker_id=None, approval_signature=None, reviewed_at=None)
    audit('reopen', 'payroll_run', actor_id=actor_id, row_id=run['id'],
          before={'status': run['status'], 'approvedBy': run.get('checker_id'), 'signature': run.get('approval_signature')},
          after={'reason': reason})
    return {'status': RunStatus.COMPUTED}


@transaction.atomic
def cancel_run(company_id: str, run_id: str, actor_id: str, roles, reason: str) -> dict:
    """Withdraw a run before it is locked: its payslips are removed, the expense payouts and held pay it had claimed
    go back to the queue, holds placed in it are cancelled. A locked run cannot be cancelled."""
    from hajiri.db.models import PayrollHold
    from hajiri.expenses.payroll import release_run_payouts
    _require_hr(roles, 'cancelling a pay run')
    run = _locked_row(company_id, run_id)
    if run['locked_at'] or run['status'] not in CANCELLABLE:
        raise ConflictError(f"run is {run['status']}; a locked run cannot be cancelled (correct it with a supplementary or "
                            'arrears run)' if run['locked_at'] else f"run is {run['status']}; it cannot be cancelled")
    removed = Payslip.objects.filter(run_id=run['id']).count()
    PayslipLine.objects.filter(payslip__run_id=run['id']).delete()
    Payslip.objects.filter(run_id=run['id']).delete()
    release_run_payouts(run['id'])
    release_run_claims(run['id'])
    PayrollHold.objects.filter(run_id=run['id'], status=PayrollHold.Status.HELD).update(
        status=PayrollHold.Status.CANCELLED, release_note='pay run cancelled')
    cancellation = {'reason': reason, 'by': str(actor_id), 'at': iso_ms(datetime.now(timezone.utc)), 'from': run['status']}
    runs(company_id).filter(pk=run['id'], status=run['status'], locked_at__isnull=True).update(
        status=RunStatus.CANCELLED, totals={}, variance={}, approved_at=None, checker_id=None, approval_signature=None,
        params={**run['params'], 'cancellation': cancellation})
    audit('cancel', 'payroll_run', actor_id=actor_id, row_id=run['id'], before={'status': run['status'], 'payslips': removed},
          after={'reason': reason})
    return {'status': RunStatus.CANCELLED, 'payslipsRemoved': removed}


@transaction.atomic
def mark_run(company_id: str, run_id: str, actor_id: str, roles, to: str, reference: str | None = None) -> dict:
    """Record that a locked run's net pay was transferred (disbursed) and then that its TDS and contributions were filed.
    HR only; with separate approval on, someone who did not prepare the run. Audited with the bank or filing reference."""
    _require_hr(roles, 'marking a pay run as paid or filed')
    run = _locked_row(company_id, run_id)
    need = RunStatus.LOCKED if to == RunStatus.DISBURSED else RunStatus.DISBURSED
    if not run['locked_at'] or run['status'] != need:
        raise ConflictError(f"run is {run['status']}; " + ('only a locked run can be marked as paid' if to == RunStatus.DISBURSED
                                                           else 'mark the run as paid before marking it as filed'))
    _not_a_preparer(company_id, run, actor_id, 'mark this pay run as paid or filed')
    stamp = {'disbursed_at': Now()} if to == RunStatus.DISBURSED else {'filed_at': Now()}
    runs(company_id).filter(pk=run['id'], status=need).update(status=to, **stamp)
    audit('mark_disbursed' if to == RunStatus.DISBURSED else 'mark_filed', 'payroll_run', actor_id=actor_id, row_id=run['id'],
          before={'status': need}, after={'status': to, **({'reference': reference} if reference else {})})
    return {'status': to}


def _assert_overtime_unchanged(run_id: str) -> None:
    """Lock: the overtime a payslip pays must still be approved with the same minutes (not rejected, re-approved,
    turned into substitute leave or paid by another run since the calculation)."""
    want: dict[str, int] = {}
    for snap in Payslip.objects.filter(run_id=run_id).values_list('inputs_snapshot', flat=True):
        for sl in (snap or {}).get('otSlips') or []:
            want[sl['id']] = sl['min']
    if not want:
        return
    # Row locks: a decision on one of these slips while the run locks (a rejection, or substitute leave given
    # instead of pay: the overtime screens lock the slip too) waits for the lock, then finds the slip posted.
    now = {str(i): m for i, st, m in OtSlip.objects.select_for_update().filter(pk__in=list(want))
           .values_list('id', 'status', 'approved_min') if st == OtSlip.Status.APPROVED}
    if now != want:
        raise ConflictError('overtime included in this run changed (rejected, re-approved, turned into substitute leave or paid '
                            'by another run) since it was calculated; calculate the run again')


def _post_overtime(run: dict, pp: dict) -> int:
    """Lock: mark as posted exactly the overtime slips the payslips paid, recorded when the run was calculated. Slips
    approved after that stay approved and are paid by the next run."""
    n = 0
    for pid, eid, snap in Payslip.objects.filter(run_id=run['id']).values_list('id', 'employee_id', 'inputs_snapshot'):
        slips = (snap or {}).get('otSlips')
        if slips is None:
            if run['run_type'] != RunType.REGULAR:
                continue
            # Calculated before this rule existed: the earlier behaviour (approved slips of the period).
            qs = OtSlip.objects.filter(employee_id=eid, local_date__range=(pp['start_ad'], pp['end_ad']), status=OtSlip.Status.APPROVED)
        elif slips:
            qs = OtSlip.objects.filter(pk__in=[sl['id'] for sl in slips], employee_id=eid, status=OtSlip.Status.APPROVED)
        else:
            continue
        n += qs.update(status=OtSlip.Status.POSTED, posted_payslip_id=pid)
    return n


def lock_run(company_id: str, run_id: str, actor_id: str) -> dict:
    from hajiri.attendance.service import lock_attendance
    from hajiri.expenses.payroll import settle_run_payouts

    run = get_run(company_id, run_id)
    run_id = run['id']
    if run['status'] != RunStatus.APPROVED:
        raise ConflictError(f"run is {run['status']}; approve it first")
    require_payroll_approval(company_id, run_id)       # locking settles payouts: the approval must still hold
    p = get_period(company_id, run['period_id'])
    pp = pay_period(company_id, run, p)
    with transaction.atomic():
        # Never two payments for the same days: a settled leaver is not locked into the regular run, and a settlement
        # does not pay salary a regular run locked meanwhile already paid.
        if run['run_type'] == RunType.REGULAR:
            settlement.assert_regular_run_lockable(company_id, run, p)
        if run['run_type'] == RunType.FINAL_SETTLEMENT:
            settlement.assert_settlement_lockable(company_id, run)
            settlement.assert_balances_unchanged(run_id)
        _assert_overtime_unchanged(run_id)
        # Conditional: two people locking (or one locking while another reopens) cannot both act.
        if not runs(company_id).filter(pk=run_id, status=RunStatus.APPROVED).update(status=RunStatus.LOCKED, locked_at=Now()):
            raise ConflictError('the run changed meanwhile; reload it')
        # A run scoped to specific employees locks only their attendance (of the days it pays); a regular run locks the period.
        only = run['params'].get('employeeIds')
        if isinstance(only, list):
            n = (latest_days().for_company(company_id)
                 .filter(employee_id__in=[as_uuid(i) for i in only], local_date__range=(pp['start_ad'], pp['end_ad']), locked_at__isnull=True)
                 .update(locked_at=Now()))
        else:
            n = lock_attendance(company_id, p['start_ad'], p['end_ad'])
            periods(company_id).filter(pk=p['id']).update(attendance_locked_at=Coalesce(F('attendance_locked_at'), Now()))
        posted = _post_overtime(run, pp)
        installments = []
        for sl_id, snapshot in Payslip.objects.filter(run_id=run_id).values_list('id', 'inputs_snapshot'):
            for li in ((snapshot or {}).get('result') or {}).get('loanInstallments') or []:
                installments.append(LoanInstallment(loan_id=li['loanId'], payslip_id=sl_id, amount=li['amount']))
        LoanInstallment.objects.bulk_create(installments, ignore_conflicts=True)
        loan_ids = {li.loan_id for li in installments}
        if loan_ids:
            repaid = sum_of(LoanInstallment.objects.filter(loan_id=OuterRef('pk')), 'amount', group='loan_id')
            Loan.objects.filter(pk__in=loan_ids, principal__lte=repaid).update(status=Loan.Status.CLOSED)
        settle_run_payouts(run_id)
        settle_run_releases(run_id, actor_id)
        # Leave paid out by a final settlement leaves the ledger (once per payslip and leave type).
        encashed = settlement.debit_encashment(run_id, actor_id) if run['run_type'] == RunType.FINAL_SETTLEMENT else 0
        audit('lock', 'payroll_run', actor_id=actor_id, row_id=run_id,
              after={'attendanceLocked': n, **({'overtimePosted': posted} if posted else {}),
                     **({'leaveEncashmentRows': encashed} if encashed else {})})
    # Company setting: payslips go to employees as soon as the run is locked (otherwise HR publishes them).
    published = publish_run(company_id, run_id, actor_id) if payroll_policy(company_id)['publishOnLock'] else 0
    return {'attendanceLocked': n, 'published': published}


@transaction.atomic
def publish_run(company_id: str, run_id: str, actor_id: str) -> int:
    run = get_run(company_id, run_id)
    if not run['locked_at']:
        raise ConflictError('only locked runs can be published')
    p = get_period(company_id, run['period_id'])
    unpublished = Payslip.objects.filter(run_id=run['id'], published_at__isnull=True)
    published = list(unpublished.select_for_update().values_list('id', 'employee_id'))
    Payslip.objects.filter(pk__in=[pid for pid, _ in published]).update(published_at=Now())
    for pid, employee_id in published:
        emp = str(employee_id)
        notify(company_id=str(company_id), user_id=user_id_for_employee(emp), employee_id=emp, template='payslip.published',
               title='Your payslip is ready', body=f"Your payslip for {bs_month_name(p['bs_year'], p['bs_month'])} is ready to view.",
               payload={'payslipId': str(pid)}, channels=('push',))
    audit('publish', 'payroll_run', actor_id=actor_id, row_id=run['id'], after={'payslips': len(published)})
    return len(published)


# ---------------------------------------------------------------- bonus pool

WORKED = (Day.PRESENT, Day.HALF_DAY, Day.HALF_DAY_LEAVE, Day.WFH, Day.ON_LEAVE)
NOT_SCHEDULED = (Day.WEEKLY_OFF, Day.HOLIDAY, Day.OFF_SHIFT, Day.UNSCHEDULED)


def bonus_allocation(company_id: str, fiscal_year_start: int, net_profit: str) -> dict:
    fy = fiscal_year(fiscal_year_start)
    rules, _ = resolve_rules(fy.end_ad)
    caps = rules.get('bonus.caps') or {'poolRate': '0.10', 'monthsCapLow': 8, 'monthsCapHigh': 6, 'lowPayThreshold': '39100',
                                       'minWorkedFraction': '0.5'}
    wage_slips = locked_payslips().filter(employee_id=OuterRef('pk'), run__run_type=RunType.REGULAR,
                                          run__period__start_ad__range=(fy.start_ad, fy.end_ad))
    year_days = latest_days().filter(employee_id=OuterRef('pk'), local_date__range=(fy.start_ad, fy.end_ad))
    emps = (Employee.objects.for_company(company_id).order_by('emp_code')
            .annotate(wages=sum_of(wage_slips, 'gross', group='employee_id'), months=count_of(wage_slips, group='employee_id'),
                      worked=count_of(year_days.filter(status__in=WORKED), group='employee_id'),
                      scheduled=count_of(year_days.exclude(status__in=NOT_SCHEDULED), group='employee_id'))
            .values('id', 'emp_code', 'wages', 'months', 'worked', 'scheduled'))
    with localcontext(ENGINE_CONTEXT):
        pool = D(net_profit) * D(caps['poolRate'])
        eligible = [e for e in emps if D(e['wages']) > 0
                    and (e['scheduled'] == 0 or D(e['worked']) / D(e['scheduled']) >= D(caps['minWorkedFraction']))]
        total_wages = D(0)
        for e in eligible:
            total_wages = total_wages + D(e['wages'])
        by_employee: dict[str, str] = {}
        detail: list[dict] = []
        for e in eligible:
            monthly = D(e['wages']) / D(max(1, int(e['months'])))
            cap_months = caps['monthsCapLow'] if monthly <= D(caps['lowPayThreshold']) else caps['monthsCapHigh']
            share = D(0) if total_wages.is_zero() else pool * D(e['wages']) / total_wages
            amount = to_dp(dmin(share, monthly * D(cap_months)), 2)
            by_employee[str(e['id'])] = to_fixed(amount, 2)
            detail.append({'employeeId': str(e['id']), 'empCode': e['emp_code'], 'wages': str(e['wages']), 'share': to_fixed(share, 2),
                           'capMonths': cap_months, 'amount': to_fixed(amount, 2)})
        return {'pool': to_fixed(pool, 2), 'byEmployee': by_employee, 'detail': detail}


__all__ = ['get_period', 'ensure_period', 'get_run', 'payroll_policy', 'preflight', 'active_employees', 'components_for',
           'blend_segments', 'compute_run', 'review_run', 'approve_run', 'lock_run', 'publish_run', 'bonus_allocation',
           'months_between', 'year_to_date', 'verified_declaration', 'BsRangeError']
