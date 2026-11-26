"""
Contractor payment reports (HR and payroll administrators):

- ledger(from, to): per payee, what was billed (approved or paid payments whose period ends in the range), what was paid
  in the range, and what is approved but not paid yet (today). With a contractorId, also that payee's payments.
- tds_register(bsYear, bsMonth): every payment paid in a Nepali month that withheld TDS (corrections too, with their
  negative TDS), with the payee's PAN and the TDS category and rate applied, and the total per category: what is
  deposited with the tax office for that month.
- cost_centres(from, to): the cost of approved and paid payments whose period ends in the range, by the cost centre
  each line's worker was placed in on the payment's last day (workforce/placement.py); lines with no worker, or a
  worker with no cost centre, are 'Not allocated'. The service charge is shared over the lines by amount; VAT is left
  out (it is a tax, not labour cost).

Each returns {'columns', 'rows', 'totals', ...}; the API serves it as JSON or CSV.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db.models import Count, Q, Sum, Value
from django.db.models.functions import Coalesce

from engines.bs_calendar import bs_month_bounds
from hajiri.core.auth import AuthUser
from hajiri.core.errors import BadRequestError
from hajiri.core.validation import plain, validate
from hajiri.db.models import ContractorPayment, ContractorPaymentLine, CostCentre
from hajiri.workforce.placement import placements

from .rates import worker
from .serializers import ReportQueryIn, TdsQueryIn
from .services import WAGE_SHEET
from .tax import D, q2

Status = ContractorPayment.Status
LIVE = (Status.APPROVED, Status.PAID)
ZERO = Value(Decimal(0))


def _cols(*pairs) -> list[dict]:
    return [{'key': k, 'header': h} for k, h in pairs]


def _range(user: AuthUser, query: dict) -> tuple[str, dict, date, date]:
    company_id = worker(user)
    q = plain(validate(ReportQueryIn, query))
    frm, to = date.fromisoformat(str(q['from'])), date.fromisoformat(str(q['to']))
    if to < frm:
        raise BadRequestError('the range cannot end before it starts')
    if (to - frm).days > 731:
        raise BadRequestError('a report covers at most two years')
    return company_id, q, frm, to


def ledger(user: AuthUser, query: dict) -> dict:
    company_id, q, frm, to = _range(user, query)
    qs = ContractorPayment.objects.for_company(company_id)
    if q.get('contractorId'):
        qs = qs.filter(contractor_id=q['contractorId'])
    billed_q = Q(status__in=LIVE, period_to__range=(frm, to))
    paid_q = Q(status=Status.PAID, paid_on__range=(frm, to))
    rows = (qs.values('contractor_id', 'contractor__code', 'contractor__name', 'contractor__kind')
            .annotate(bills=Count('id', filter=billed_q),
                      gross=Coalesce(Sum('gross', filter=billed_q), ZERO), service=Coalesce(Sum('service_charge', filter=billed_q), ZERO),
                      vat=Coalesce(Sum('vat', filter=billed_q), ZERO), tds=Coalesce(Sum('tds', filter=billed_q), ZERO),
                      billed=Coalesce(Sum('net', filter=billed_q), ZERO), paid=Coalesce(Sum('net', filter=paid_q), ZERO),
                      outstanding=Coalesce(Sum('net', filter=Q(status=Status.APPROVED)), ZERO))
            .order_by('contractor__code'))
    out = []
    for r in rows:
        if not (r['bills'] or r['paid'] or r['outstanding']):
            continue
        out.append({'contractorId': str(r['contractor_id']) if r['contractor_id'] else None,
                    'code': r['contractor__code'] or '—', 'name': r['contractor__name'] or WAGE_SHEET,
                    'kind': r['contractor__kind'] or 'direct_workers', 'bills': r['bills'],
                    **{k: str(q2(r[k])) for k in ('gross', 'service', 'vat', 'tds', 'billed', 'paid', 'outstanding')}})
    totals = {k: str(q2(sum((D(r[k]) for r in out), Decimal(0)))) for k in
              ('gross', 'service', 'vat', 'tds', 'billed', 'paid', 'outstanding')}
    result = {'from': str(frm), 'to': str(to), 'rows': out, 'totals': totals,
              'columns': _cols(('code', 'Code'), ('name', 'Payee'), ('bills', 'Bills'), ('gross', 'Work'),
                               ('service', 'Service charge'), ('vat', 'VAT'), ('tds', 'TDS'), ('billed', 'Billed (to pay)'),
                               ('paid', 'Paid'), ('outstanding', 'Approved, not paid'))}
    if q.get('contractorId'):
        result['payments'] = [
            {'id': str(p['id']), 'status': p['status'], 'from': str(p['period_from']), 'to': str(p['period_to']),
             'invoiceNo': p['invoice_no'], 'net': str(q2(p['net'])), 'paidOn': str(p['paid_on']) if p['paid_on'] else None}
            for p in qs.filter(Q(period_to__range=(frm, to)) | Q(paid_on__range=(frm, to)))
            .order_by('period_from', 'created_at').values('id', 'status', 'period_from', 'period_to', 'invoice_no', 'net', 'paid_on')]
    return result


def tds_register(user: AuthUser, query: dict) -> dict:
    company_id = worker(user)
    q = plain(validate(TdsQueryIn, query))
    m = bs_month_bounds(q['bsYear'], q['bsMonth'])
    frm, to = str(m['startAd']), str(m['endAd'])
    pays = (ContractorPayment.objects.for_company(company_id)
            .filter(status=Status.PAID, paid_on__range=(frm, to)).exclude(tds=0)
            .order_by('paid_on', 'contractor__code')
            .values('id', 'paid_on', 'invoice_no', 'gross', 'service_charge', 'tds', 'tax', 'tds_category', 'corrects_id',
                    'contractor__code', 'contractor__name', 'contractor__pan', 'contractor__tds_category'))
    rows, by_cat = [], defaultdict(lambda: {'count': 0, 'base': Decimal(0), 'tds': Decimal(0)})
    for p in pays:
        tax = p['tax'] or {}
        cat = tax.get('tdsCategory') or p['tds_category'] or p['contractor__tds_category'] or '—'
        base = q2(D(p['gross']) + D(p['service_charge']))
        rows.append({'paymentId': str(p['id']), 'paidOn': str(p['paid_on']), 'code': p['contractor__code'] or '—',
                     'name': p['contractor__name'] or WAGE_SHEET, 'pan': p['contractor__pan'], 'invoiceNo': p['invoice_no'],
                     'category': tax.get('tdsLabel') or cat, 'rate': tax.get('tdsRate'), 'basis': tax.get('tdsBasis'),
                     'base': str(base), 'tds': str(q2(p['tds'])), 'correction': bool(p['corrects_id'])})
        c = by_cat[tax.get('tdsLabel') or cat]
        c['count'] += 1
        c['base'] += base
        c['tds'] += D(p['tds'])
    return {'bsYear': q['bsYear'], 'bsMonth': q['bsMonth'], 'from': frm, 'to': to, 'rows': rows,
            'byCategory': [{'category': k, 'count': v['count'], 'base': str(q2(v['base'])), 'tds': str(q2(v['tds']))}
                           for k, v in sorted(by_cat.items())],
            'totals': {'base': str(q2(sum((D(r['base']) for r in rows), Decimal(0)))),
                       'tds': str(q2(sum((D(r['tds']) for r in rows), Decimal(0))))},
            'columns': _cols(('paidOn', 'Paid on'), ('code', 'Code'), ('name', 'Payee'), ('pan', 'PAN'),
                             ('invoiceNo', 'Bill number'), ('category', 'TDS category'), ('rate', 'Rate %'),
                             ('base', 'Amount before VAT'), ('tds', 'TDS'))}


def cost_centres(user: AuthUser, query: dict) -> dict:
    company_id, q, frm, to = _range(user, query)
    pays = ContractorPayment.objects.for_company(company_id).filter(status__in=LIVE, period_to__range=(frm, to))
    if q.get('contractorId'):
        pays = pays.filter(contractor_id=q['contractorId'])
    pays = {p['id']: p for p in pays.values('id', 'period_to', 'gross', 'service_charge')}
    lines = list(ContractorPaymentLine.objects.for_company(company_id).filter(payment_id__in=list(pays))
                 .values('payment_id', 'employee_id', 'amount'))
    by_day: dict[date, set[str]] = defaultdict(set)
    for ln in lines:
        if ln['employee_id']:
            by_day[pays[ln['payment_id']]['period_to']].add(str(ln['employee_id']))
    placed = {day: placements(company_id, day, ids) for day, ids in by_day.items()}
    acc = defaultdict(lambda: {'amount': Decimal(0), 'workers': set()})
    for ln in lines:
        p = pays[ln['payment_id']]
        share = D(ln['amount']) + (D(p['service_charge']) * D(ln['amount']) / D(p['gross']) if p['gross'] else Decimal(0))
        cc = None
        if ln['employee_id']:
            cc = (placed[p['period_to']].get(str(ln['employee_id'])) or {}).get('cost_centre_id')
            acc[cc]['workers'].add(str(ln['employee_id']))
        acc[cc]['amount'] += share
    names = {str(c['id']): c for c in CostCentre.objects.for_company(company_id).filter(pk__in=[k for k in acc if k])
             .values('id', 'code', 'name_en')}
    rows = sorted(({'costCentreId': k, 'code': names[k]['code'] if k else '—',
                    'name': names[k]['name_en'] if k else 'Not allocated', 'workers': len(v['workers']),
                    'amount': str(q2(v['amount']))} for k, v in acc.items()), key=lambda r: (r['costCentreId'] is None, r['code']))
    return {'from': str(frm), 'to': str(to), 'rows': rows,
            'totals': {'amount': str(q2(sum((D(r['amount']) for r in rows), Decimal(0))))},
            'columns': _cols(('code', 'Code'), ('name', 'Cost centre'), ('workers', 'Workers'),
                             ('amount', 'Cost before VAT'))}
