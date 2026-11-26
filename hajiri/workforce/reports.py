"""
Workforce reports: headcount on a date by cost centre, worker category and
engagement, so direct and contract workers show side by side; and the labour cost of a pay run by cost centre.
"""
from __future__ import annotations

from collections import Counter
from datetime import date

from hajiri.core.auth import AuthUser
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError
from hajiri.db.models import Contractor, CostCentre, Employee, WorkerCategory

from .catalog import _reader
from .placement import placements


def headcount(user: AuthUser, query: dict) -> dict:
    """Active people on `date` (default today) with an assignment that day, counted by (cost centre, category,
    engagement, supplier). Rows without a value say so ('No cost centre', 'No category')."""
    company_id = _reader(user)
    raw = (query or {}).get('date')
    try:
        on = date.fromisoformat(raw) if raw else npt_today()
    except ValueError:
        raise BadRequestError('date must be YYYY-MM-DD') from None
    active = set(str(i) for i in Employee.objects.for_company(company_id)
                 .exclude(status=Employee.Status.EXITED).values_list('id', flat=True))
    rows = {eid: p for eid, p in placements(company_id, on).items() if eid in active}
    names = {
        'cc': {str(i): f'{c} {n}' for i, c, n in CostCentre.objects.for_company(company_id).values_list('id', 'code', 'name_en')},
        'cat': {str(i): n for i, n in WorkerCategory.objects.for_company(company_id).values_list('id', 'name_en')},
        'sup': {str(i): n for i, n in Contractor.objects.for_company(company_id).values_list('id', 'name')},
    }
    counts = Counter((p['cost_centre_id'], p['worker_category_id'], p['engagement_type'], p['contractor_id'])
                     for p in rows.values())
    out = [{'costCentreId': cc, 'costCentre': names['cc'].get(cc, 'No cost centre') if cc else 'No cost centre',
            'workerCategoryId': cat, 'workerCategory': names['cat'].get(cat, 'No category') if cat else 'No category',
            'engagementType': eng, 'contractorId': sup, 'contractor': names['sup'].get(sup) if sup else None, 'people': n}
           for (cc, cat, eng, sup), n in counts.items()]
    out.sort(key=lambda r: (r['costCentre'], r['workerCategory'], r['engagementType'], r['contractor'] or ''))
    by_engagement = Counter(p['engagement_type'] for p in rows.values())
    return {'date': on, 'rows': out, 'total': len(rows), 'direct': by_engagement.get('direct', 0),
            'contractLabour': by_engagement.get('contract_labour', 0)}


def cost_centre_totals(user: AuthUser, query: dict) -> dict:
    """
    GET /workforce/cost-centre-totals?runId=: a pay run's payslips totalled by the cost centre each person was paid
    under (the placement the payslip keeps; payroll/runs.py run_placements): headcount, gross, overtime, allowances,
    employer contributions, labour cost (gross plus employer contributions) and net. Payslips calculated before
    placements were kept are counted as 'not recorded'. Payroll roles only: these are pay totals.
    """
    from decimal import Decimal

    from hajiri.core.validation import parse_uuid
    from hajiri.db.models import PayrollRun, Payslip, PayslipLine
    from hajiri.payroll.services import _cid, require_payroll
    require_payroll(user)
    company_id = _cid(user)
    raw = (query or {}).get('runId')
    if not raw:
        raise BadRequestError('runId required')
    run = (PayrollRun.objects.for_company(company_id).filter(pk=parse_uuid(raw))
           .values('id', 'run_type', 'status', 'period__bs_year', 'period__bs_month').first())
    if run is None:
        from hajiri.core.errors import NotFoundError
        raise NotFoundError('payroll run not found')
    slips = list(Payslip.objects.for_company(company_id).filter(run_id=run['id'])
                 .values('id', 'gross', 'net', 'employer_statutory', 'inputs_snapshot__placement', 'inputs_snapshot__allowances'))
    ot = dict(PayslipLine.objects.for_company(company_id).filter(payslip_id__in=[s['id'] for s in slips], component_code='OT')
              .values_list('payslip_id', 'amount'))
    zero = Decimal('0')
    groups: dict = {}
    for s in slips:
        place = s['inputs_snapshot__placement']
        key = 'not_recorded' if place is None else (place.get('costCentreId') or 'none')
        g = groups.setdefault(key, {'headcount': 0, 'gross': zero, 'overtime': zero, 'allowances': zero,
                                    'employerContributions': zero, 'net': zero, 'place': place})
        g['headcount'] += 1
        g['gross'] += s['gross']
        g['net'] += s['net']
        g['employerContributions'] += s['employer_statutory']
        g['overtime'] += ot.get(s['id'], zero)
        g['allowances'] += sum((Decimal(a['amount']) for a in s['inputs_snapshot__allowances'] or []), zero)
    money = lambda v: f'{v:.2f}'  # noqa: E731
    rows = []
    for key, g in groups.items():
        place = g.pop('place') or {}
        label = ('Not recorded (calculated before placements were kept)' if key == 'not_recorded' else 'No cost centre'
                 if key == 'none' else f"{place.get('costCentreCode')} {place.get('costCentreName')}")
        rows.append({'costCentreId': key if key not in ('none', 'not_recorded') else None, 'costCentre': label,
                     'recorded': key != 'not_recorded', 'headcount': g['headcount'],
                     **{k: money(v) for k, v in g.items() if k != 'headcount'},
                     'labourCost': money(g['gross'] + g['employerContributions'])})
    rows.sort(key=lambda r: (r['costCentreId'] is None, r['costCentre']))
    total = {k: money(sum((Decimal(r[k]) for r in rows), zero))
             for k in ('gross', 'overtime', 'allowances', 'employerContributions', 'labourCost', 'net')}
    return {'run': {'id': str(run['id']), 'runType': run['run_type'], 'status': run['status'],
                    'bsYear': run['period__bs_year'], 'bsMonth': run['period__bs_month']},
            'costCentres': rows, 'total': {**total, 'headcount': sum(r['headcount'] for r in rows)}}
