"""
Salary assignment history.

- `write_assignment` puts a new assignment in force without losing what it replaces: assignments that start on or after
  the new start are superseded and the one in force on that date is closed the day before, each copied first, exactly
  as it was, into the append-only salary_assignment_history.
- The audit entry keeps the amounts, before and after, encrypted with the field cipher (`protect_amounts`) instead of
  '***'; only the payroll history endpoint, for users who may see pay, decrypts them (`reveal_amounts`).
- `locked_pay_through` says how far pay is already locked: a salary starting on or before that date is backdated, and
  always needs a second HR user's approval (services.create_assignment).
"""
from __future__ import annotations

import base64
import json
from datetime import date, timedelta

from django.db.backends.postgresql.psycopg_any import DateRange
from django.db.models import F, Max, OuterRef, Subquery
from django.db.models.functions import Coalesce, Now

from hajiri.core.audit import audit
from hajiri.core.crypto import field_cipher
from hajiri.db.models import (AppUser, AuditLog, Employee, PayrollRun, Payslip, SalaryAssignment, SalaryAssignmentHistory,
                              SalaryStructureVersion)

RunType = PayrollRun.RunType


def _aad(employee_id: str) -> str:
    return f'salary_assignment:{employee_id}'


def protect_amounts(employee_id: str, amounts: dict) -> dict:
    """Amounts for an audit entry: AES-GCM under the field key, bound to the employee (an entry copied onto another
    employee does not decrypt)."""
    blob = field_cipher().encrypt(json.dumps(amounts, sort_keys=True, ensure_ascii=False), _aad(str(employee_id)))
    return {'protected': base64.b64encode(blob).decode('ascii')}


def reveal_amounts(employee_id: str, value) -> dict | None:
    """The amounts of an audit entry, or None where they were not recorded ('***' before this version)."""
    if not isinstance(value, dict) or not isinstance(value.get('protected'), str):
        return None
    try:
        return json.loads(field_cipher().decrypt(base64.b64decode(value['protected']), _aad(str(employee_id))))
    except (ValueError, TypeError):
        return None


def locked_pay_through(company_id: str, employee_id: str) -> date | None:
    """The last day of pay already locked that a new salary could change: the end of the latest period with a locked
    regular run (it paid everyone employed then, and a salary added later for those days is pay after the fact), or
    of one where this employee has a locked final-settlement payslip."""
    regular = (PayrollRun.objects.filter(company_id=company_id, run_type=RunType.REGULAR, locked_at__isnull=False)
               .aggregate(m=Max('period__end_ad'))['m'])
    settled = (Payslip.objects.filter(employee_id=employee_id, run__company_id=company_id, run__locked_at__isnull=False,
                                      run__run_type=RunType.FINAL_SETTLEMENT)
               .aggregate(m=Max('run__period__end_ad'))['m'])
    found = [d for d in (regular, settled) if d is not None]
    return max(found) if found else None


def _iso(d: date | None) -> str | None:
    return None if d is None else d.isoformat()


def _last_day(r) -> str | None:
    """The inclusive last day of a canonical [lower, upper) date range; None when open-ended."""
    return None if r.upper is None else (r.upper - timedelta(days=1)).isoformat()


def _wage_audit(employee_id: str, basis: str, rate: str | None) -> dict:
    """A daily or hourly wage in an audit entry: the basis, and the rate protected like the amounts."""
    return {} if basis == 'monthly' else {'wageBasis': basis, 'wageRate': protect_amounts(employee_id, {'rate': rate})}


def _wage_shown(employee_id: str, entry: dict) -> dict:
    rate = reveal_amounts(employee_id, entry.get('wageRate'))
    return {'wageBasis': entry.get('wageBasis') or 'monthly', 'wageRate': (rate or {}).get('rate')}


def write_assignment(b: dict, actor_id: str, extra_audit: dict | None = None) -> dict:
    """Put b in force from b['from'] (inside the caller's transaction). Returns how many assignments it superseded and
    closed."""
    employee_id = str(b['employeeId'])
    start = b['from'] if isinstance(b['from'], date) else date.fromisoformat(str(b['from']))
    extra = extra_audit or {}
    # Row locks on the employee's assignments: two approvals applied at once cannot both replace the same rows.
    rows = list(SalaryAssignment.objects.select_for_update().filter(employee_id=employee_id))
    superseded = [r for r in rows if r.valid.lower is not None and r.valid.lower >= start]
    closed = [r for r in rows if (r.valid.lower is None or r.valid.lower < start) and (r.valid.upper is None or r.valid.upper > start)]
    basis = b.get('wageBasis') or 'monthly'
    rate = b.get('wageRate') if basis != 'monthly' else None
    history = [SalaryAssignmentHistory(
        employee_id=employee_id, structure_version_id=r.structure_version_id, valid=r.valid, base_amounts=r.base_amounts,
        wage_basis=r.wage_basis, wage_rate=r.wage_rate,
        created_by_id=r.created_by_id, created_at=r.created_at, change=change, replaced_from=start, changed_by_id=actor_id,
        request_id=extra.get('requestId'), valid_after=DateRange(r.valid.lower, start, '[)') if change == 'closed' else None)
        for change, group in (('superseded', superseded), ('closed', closed)) for r in group]
    if history:
        SalaryAssignmentHistory.objects.bulk_create(history)
    if superseded:
        SalaryAssignment.objects.filter(employee_id=employee_id, valid__startswith__gte=start).delete()
    for r in closed:
        SalaryAssignment.objects.filter(employee_id=employee_id, valid=r.valid).update(valid=DateRange(r.valid.lower, start, '[)'))
    SalaryAssignment.objects.create(employee_id=employee_id, structure_version_id=b['structureVersionId'],
                                    valid=DateRange(start, None), base_amounts=b['baseAmounts'], created_by_id=actor_id,
                                    wage_basis=basis, wage_rate=rate)
    (SalaryStructureVersion.objects.filter(pk=b['structureVersionId'])
     .update(frozen_at=Coalesce(F('frozen_at'), Now())))
    replaced = [{'change': h.change, 'from': _iso(h.valid.lower), 'to': _last_day(h.valid),
                 'toAfter': _last_day(h.valid_after) if h.valid_after else None,
                 'structureVersionId': str(h.structure_version_id), 'baseAmounts': protect_amounts(employee_id, h.base_amounts),
                 **_wage_audit(employee_id, h.wage_basis, None if h.wage_rate is None else f'{h.wage_rate:.2f}')}
                for h in history]
    audit('create', 'salary_assignment', actor_id=actor_id, row_id=employee_id,
          **({'before': {'replaced': replaced}} if replaced else {}),
          after={**{k: v for k, v in b.items() if k not in ('wageBasis', 'wageRate')}, 'from': start.isoformat(),
                 'baseAmounts': protect_amounts(employee_id, b['baseAmounts']), **_wage_audit(employee_id, basis, rate), **extra})
    return {'superseded': len(superseded), 'closed': len(closed)}


def history(company_id: str, employee_id: str) -> dict:
    """Everything recorded about one person's salary: the assignments in force, the versions replaced, and each change
    from the audit log with its amounts (None where an entry from before this version masked them)."""
    emp = (Employee.objects.for_company(company_id).filter(pk=employee_id)
           .values('id', 'emp_code', 'name_en').first())
    if not emp:
        return {}
    name = AppUser.objects.filter(pk=OuterRef('actor_id')).values('name')[:1]
    struct = {'structure_code': F('structure_version__structure__code'), 'version': F('structure_version__version')}
    current = [{'from': _iso(a['valid'].lower), 'to': _last_day(a['valid']), 'structureVersionId': str(a['structure_version_id']),
                'structureCode': a['structure_code'], 'version': a['version'], 'baseAmounts': a['base_amounts'],
                'createdAt': a['created_at'], 'wageBasis': a['wage_basis'],
                'wageRate': None if a['wage_rate'] is None else f"{a['wage_rate']:.2f}"}
               for a in SalaryAssignment.objects.filter(employee_id=employee_id).order_by('-valid__startswith')
               .values('valid', 'structure_version_id', 'base_amounts', 'created_at', 'wage_basis', 'wage_rate', **struct)]
    changed_by = AppUser.objects.filter(pk=OuterRef('changed_by')).values('name')[:1]
    replaced = [{'change': h['change'], 'from': _iso(h['valid'].lower), 'to': _last_day(h['valid']),
                 'toAfter': _last_day(h['valid_after']) if h['valid_after'] else None, 'replacedFrom': _iso(h['replaced_from']),
                 'structureVersionId': str(h['structure_version_id']), 'structureCode': h['structure_code'], 'version': h['version'],
                 'baseAmounts': h['base_amounts'], 'createdAt': h['created_at'], 'changedAt': h['changed_at'],
                 'changedBy': h['changed_by_name'], 'requestId': None if h['request_id'] is None else str(h['request_id']),
                 'wageBasis': h['wage_basis'], 'wageRate': None if h['wage_rate'] is None else f"{h['wage_rate']:.2f}"}
                for h in SalaryAssignmentHistory.objects.filter(employee_id=employee_id).order_by('-changed_at', '-id')
                .annotate(changed_by_name=Subquery(changed_by))
                .values('change', 'valid', 'valid_after', 'replaced_from', 'structure_version_id', 'base_amounts', 'created_at',
                        'changed_at', 'request_id', 'changed_by_name', 'wage_basis', 'wage_rate', **struct)]
    entries = list(AuditLog.objects.filter(table_name='salary_assignment', row_id=str(employee_id)).order_by('-id')
                   .annotate(actor_name=Subquery(name)).values('occurred_at', 'actor_name', 'before', 'after')[:200])
    makers = {str(m) for e in entries if isinstance(e['after'], dict) and (m := e['after'].get('requestedBy'))}
    maker_names = {str(u['id']): u['name'] for u in AppUser.objects.filter(pk__in=makers).values('id', 'name')} if makers else {}
    changes = []
    for e in entries:
        after = e['after'] if isinstance(e['after'], dict) else {}
        before = e['before'] if isinstance(e['before'], dict) else {}
        changes.append({
            'at': e['occurred_at'], 'by': e['actor_name'], 'from': after.get('from'),
            'structureVersionId': after.get('structureVersionId'), 'baseAmounts': reveal_amounts(employee_id, after.get('baseAmounts')),
            'amountsRecorded': isinstance(after.get('baseAmounts'), dict),
            'requestedBy': maker_names.get(str(after.get('requestedBy'))) if after.get('requestedBy') else None,
            'requestId': after.get('requestId'), **_wage_shown(employee_id, after),
            'replaced': [{**r, 'baseAmounts': reveal_amounts(employee_id, r.get('baseAmounts')), **_wage_shown(employee_id, r)}
                         for r in before.get('replaced') or []],
        })
    return {'employee': {'id': str(emp['id']), 'empCode': emp['emp_code'], 'name': emp['name_en']},
            'current': current, 'replaced': replaced, 'changes': changes}
