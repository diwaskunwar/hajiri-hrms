"""
The statutory deposit register and the compliance calendar.

For each BS month of a fiscal year: what locked payslips withheld or contributed (TDS; SSF employee + employer; PF
employee + employer + gratuity, as the retirement deposit report counts it; CIT), what has been recorded as deposited,
the due date (the 25th of the following Nepali month, the usual deadline for TDS and fund deposits; confirm it for each
fund with the accountant) and a status: nothing due, due, overdue, partial or deposited.

The e-TDS worksheet is the TDS deposit report (PAN, taxable pay, social security tax, income tax, total TDS per
employee) as a CSV to transcribe into, or check against, the IRD e-TDS template; its exact upload layout is the IRD's,
so check the columns before uploading.
"""
from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db import transaction
from django.db.models import Sum

from engines.bs_calendar import BsDate, ad_to_bs, bs_to_ad, days_in_bs_month
from engines.bs_calendar.data import FISCAL_YEAR_START_MONTH
from hajiri.core.audit import audit
from hajiri.core.bsdate import bs_month_name
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError, NotFoundError
from hajiri.core.scoping import as_uuid
from hajiri.db.models import PayrollRun, Payslip, PayslipLine, StatutoryDeposit

KINDS = {'tds': 'TDS', 'ssf': 'SSF', 'pf': 'Provident fund', 'cit': 'CIT'}
LINE_KINDS = {'SSF_EE': 'ssf', 'SSF_ER': 'ssf', 'PF_EE': 'pf', 'PF_ER': 'pf', 'GRATUITY': 'pf', 'CIT': 'cit'}
DUE_DAY = 25
ZERO = Decimal('0.00')


def fiscal_months(start_year: int) -> list[tuple[int, int]]:
    return [(start_year + (m < FISCAL_YEAR_START_MONTH), m) for m in [*range(FISCAL_YEAR_START_MONTH, 13),
                                                                      *range(1, FISCAL_YEAR_START_MONTH)]]


def current_fiscal_year(today: date | None = None) -> int:
    bs = ad_to_bs(today or npt_today())
    return bs.year if bs.month >= FISCAL_YEAR_START_MONTH else bs.year - 1


def due_date(bs_year: int, bs_month: int) -> date:
    y, m = (bs_year + 1, 1) if bs_month == 12 else (bs_year, bs_month + 1)
    return date.fromisoformat(bs_to_ad(BsDate(y, m, min(DUE_DAY, days_in_bs_month(y, m)))))


def _payable(company_id: str, months: list[tuple[int, int]]) -> dict:
    years = {y for y, _ in months}
    out: dict = defaultdict(lambda: defaultdict(lambda: ZERO))
    slips = Payslip.objects.for_company(company_id).filter(run__locked_at__isnull=False, run__period__bs_year__in=years) \
        .exclude(run__status='cancelled')
    for r in slips.values('run__period__bs_year', 'run__period__bs_month').annotate(tds=Sum('tds')):
        out[(r['run__period__bs_year'], r['run__period__bs_month'])]['tds'] += Decimal(r['tds'] or 0)
    for r in (PayslipLine.objects.for_company(company_id).filter(payslip__in=slips, component_code__in=LINE_KINDS)
              .values('payslip__run__period__bs_year', 'payslip__run__period__bs_month', 'component_code')
              .annotate(amount=Sum('amount'))):
        key = (r['payslip__run__period__bs_year'], r['payslip__run__period__bs_month'])
        out[key][LINE_KINDS[r['component_code']]] += Decimal(r['amount'] or 0)
    return out


def _deposited(company_id: str, months: list[tuple[int, int]]) -> dict:
    out: dict = defaultdict(lambda: defaultdict(lambda: ZERO))
    rows: dict = defaultdict(list)
    for d in StatutoryDeposit.objects.for_company(company_id).filter(bs_year__in={y for y, _ in months}).order_by('deposited_on'):
        out[(d.bs_year, d.bs_month)][d.kind] += d.amount
        rows[(d.bs_year, d.bs_month)].append({'id': str(d.id), 'kind': d.kind, 'amount': f'{d.amount:.2f}',
                                              'depositedOn': d.deposited_on.isoformat(), 'reference': d.reference})
    return out, rows


def _status(payable: Decimal, deposited: Decimal, due: date, today: date) -> str:
    if payable <= 0:
        return 'nothing'
    if deposited >= payable:
        return 'deposited'
    if today > due:
        return 'overdue'
    return 'partial' if deposited > 0 else 'due'


def register(company_id: str, start_year: int | None = None) -> dict:
    start_year = start_year or current_fiscal_year()
    months = fiscal_months(start_year)
    today = npt_today()
    pay = _payable(company_id, months)
    dep, dep_rows = _deposited(company_id, months)
    out = []
    for y, m in months:
        due = due_date(y, m)
        kinds = []
        for k, label in KINDS.items():
            p, d = pay[(y, m)][k].quantize(Decimal('0.01')), dep[(y, m)][k]
            kinds.append({'kind': k, 'label': label, 'payable': f'{p:.2f}', 'deposited': f'{d:.2f}',
                          'status': _status(p, d, due, today)})
        out.append({'bsYear': y, 'bsMonth': m, 'label': bs_month_name(y, m), 'dueOn': due.isoformat(),
                    'kinds': kinds, 'deposits': dep_rows[(y, m)]})
    return {'fiscalYear': f'{start_year}/{str(start_year + 1)[-2:]}', 'startYear': start_year, 'months': out}


@transaction.atomic
def record_deposit(company_id: str, body: dict, actor_id: str) -> dict:
    if body['kind'] not in KINDS:
        raise BadRequestError('Unknown deposit kind.')
    if Decimal(str(body['amount'])) <= 0:
        raise BadRequestError('The amount must be more than zero.')
    d = StatutoryDeposit.objects.create(company_id=company_id, bs_year=body['bsYear'], bs_month=body['bsMonth'],
                                        kind=body['kind'], amount=body['amount'], deposited_on=body['depositedOn'],
                                        reference=body['reference'], recorded_by_id=actor_id)
    audit('statutory_deposit', 'statutory_deposit', actor_id=actor_id, row_id=d.id,
          after={'kind': d.kind, 'month': f'{d.bs_year}-{d.bs_month}', 'amount': str(d.amount), 'reference': d.reference})
    return {'id': str(d.id)}


@transaction.atomic
def delete_deposit(company_id: str, deposit_id: str, actor_id: str) -> dict:
    d = StatutoryDeposit.objects.for_company(company_id).filter(pk=as_uuid(deposit_id)).first()
    if d is None:
        raise NotFoundError('deposit not found')
    audit('statutory_deposit_delete', 'statutory_deposit', actor_id=actor_id, row_id=d.id,
          before={'kind': d.kind, 'month': f'{d.bs_year}-{d.bs_month}', 'amount': str(d.amount), 'reference': d.reference})
    d.delete()
    return {'ok': True}


def etds_csv(user, bs_year: int, bs_month: int) -> tuple[str, str]:
    from hajiri.payroll.compliance import tax_deposit
    rep = tax_deposit(user, {'bsYear': bs_year, 'bsMonth': bs_month, 'format': 'csv'})
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator='\r\n')
    w.writerow(['S.N.', 'PAN', 'Name', 'Employee code', 'Taxable pay', 'Social security tax', 'Income tax', 'Total TDS'])
    for n, r in enumerate(rep['rows'], 1):
        w.writerow([n, r['pan'] or '', r['name'], r['empCode'], r['taxable'], r['sst'], r['incomeTax'], r['tds']])
    return buf.getvalue(), f'etds-worksheet-{bs_year}-{bs_month:02d}.csv'


def calendar(company_id: str, today: date | None = None) -> list[dict]:
    """Deadlines and gaps to act on: unpaid statutory deposits of this and last fiscal year, and past months whose
    regular pay run is not locked. Overdue first, then by date."""
    today = today or npt_today()
    fy = current_fiscal_year(today)
    items = []
    for start in (fy - 1, fy):
        for mth in register(company_id, start)['months']:
            due = date.fromisoformat(mth['dueOn'])
            for k in mth['kinds']:
                if k['status'] in ('due', 'partial', 'overdue'):
                    left = Decimal(k['payable']) - Decimal(k['deposited'])
                    items.append({'kind': 'deposit', 'title': f"Deposit {k['label']} for {mth['label']}",
                                  'detail': f'Rs {left:,.2f} to deposit', 'dueOn': mth['dueOn'],
                                  'status': 'overdue' if k['status'] == 'overdue' else 'due',
                                  'daysLeft': (due - today).days, 'link': '/finance/statutory'})
    cur = ad_to_bs(today)
    locked = {(y, m) for y, m in PayrollRun.objects.for_company(company_id).filter(run_type='regular',
                                                                                  locked_at__isnull=False)
              .values_list('period__bs_year', 'period__bs_month')}
    prev = (cur.year - 1, 12) if cur.month == 1 else (cur.year, cur.month - 1)
    if prev not in locked and PayrollRun.objects.for_company(company_id).exists():
        due = due_date(*prev)
        items.append({'kind': 'payroll', 'title': f'Lock the payroll for {bs_month_name(*prev)}',
                      'detail': 'Statutory deposits for the month depend on it', 'dueOn': due.isoformat(),
                      'status': 'overdue' if today > due else 'due', 'daysLeft': (due - today).days,
                      'link': '/payroll'})
    items.sort(key=lambda i: (i['status'] != 'overdue', i['dueOn']))
    return items
