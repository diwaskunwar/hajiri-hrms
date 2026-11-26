"""
What a person's worker category and engagement decide elsewhere. Small, read-only
hooks the leave, attendance and payroll code call; with no category and a direct engagement every answer is what it
was before this module existed.

- ot_eligible(employee_id, on, default): the category's overtime override, else `default` (the employee's flag).
- leave_allowed(employee_id, on, leave_code): False only when the category on that day lists leave codes without it.
- leave_codes(company_id, on, employee_ids): {employee_id: codes or None} for batch jobs (accrual).
- payroll_exclusions(company_id, rows, end): {employee_id: reason} for people payroll leaves out: contract labour of
  a supplier not paid through payroll, contract workers the company pays through contractor payments, and categories
  marked not paid through payroll. Decided by the assignment on
  the last day the person is employed in the period.
- ot_overrides(company_id, rows, end): {employee_id: bool} where the category overrides overtime eligibility, so pay
  runs pay the overtime attendance computed under the same rule.
"""
from __future__ import annotations

from datetime import date

from hajiri.db.models import EmployeeAssignment


def _day(on) -> date:
    return date.fromisoformat(on) if isinstance(on, str) else on


def _on(employee_id, on):
    # Scoped by the person: the leave and attendance hooks pass an employee their caller already scoped (tenancy baseline).
    return EmployeeAssignment.objects.filter(employee_id=employee_id, valid__contains=_day(on))


def ot_eligible(employee_id, on, default: bool) -> bool:
    override = _on(employee_id, on).values_list('worker_category__ot_eligible', flat=True).first()
    return bool(default) if override is None else override


def leave_allowed(employee_id, on, leave_code: str) -> bool:
    codes = _on(employee_id, on).values_list('worker_category__leave_codes', flat=True).first()
    return codes is None or leave_code in codes


def leave_codes(company_id, on, employee_ids) -> dict[str, list[str] | None]:
    rows = (EmployeeAssignment.objects.for_company(company_id).filter(valid__contains=_day(on), employee_id__in=list(employee_ids))
            .values_list('employee_id', 'worker_category__leave_codes'))
    return {str(e): codes for e, codes in rows}


def _last_day_rows(company_id, rows: list[dict], end) -> dict[str, dict]:
    """The assignment of each payroll row on the last day the person is employed in the period (the period end, or
    the exit date when earlier), with what payroll needs from its category and supplier."""
    end = _day(end)
    by_day: dict[date, list[str]] = {}
    for r in rows:
        last = min(end, _day(r['exit_date'])) if r.get('exit_date') else end
        by_day.setdefault(last, []).append(r['id'])
    out: dict[str, dict] = {}
    for day, ids in by_day.items():
        for a in (EmployeeAssignment.objects.for_company(company_id).filter(valid__contains=day, employee_id__in=ids)
                  .values('employee_id', 'engagement_type', 'contractor__name', 'contractor__payroll_included',
                          'worker_category__name_en', 'worker_category__payroll_eligible', 'worker_category__ot_eligible')):
            out[str(a['employee_id'])] = a
    return out


def payroll_exclusions(company_id, rows: list[dict], end) -> dict[str, str]:
    """`rows` are payroll employee rows ({'id', 'exit_date', ...}); returns {employee_id: reason} for those left out."""
    out: dict[str, str] = {}
    for eid, a in _last_day_rows(company_id, rows, end).items():
        if a['engagement_type'] == EmployeeAssignment.EngagementType.CONTRACT_LABOUR and not a['contractor__payroll_included']:
            out[eid] = f"contract labour of {a['contractor__name']}, paid by the supplier"
        elif a['engagement_type'] == EmployeeAssignment.EngagementType.DIRECT_CONTRACT:
            out[eid] = 'contract worker, paid through contractor payments'
        elif a['worker_category__name_en'] is not None and a['worker_category__payroll_eligible'] is False:
            out[eid] = f"{a['worker_category__name_en']}: not paid through payroll"
    return out


def ot_overrides(company_id, rows: list[dict], end) -> dict[str, bool]:
    """{employee_id: overtime eligibility} where the worker category on the last employed day overrides the flag."""
    return {eid: a['worker_category__ot_eligible'] for eid, a in _last_day_rows(company_id, rows, end).items()
            if a['worker_category__ot_eligible'] is not None}
