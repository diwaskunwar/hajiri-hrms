"""
Journal vouchers for the company's accounting software, made from what payroll and contractor payments locked or paid.

A voucher per source record, at most one live (a partial unique index; a voided one may be made again):

  payroll_accrual    a locked pay run: earnings and employer contributions debited to their expense accounts, split by
                     each employee's cost centre on the period's last day; deductions, employer contributions and net
                     pay credited to their liability (or asset) accounts.
  payroll_payment    a run marked paid (disbursed): salary payable debited, bank credited, for its net pay.
  contractor_bill    an approved or paid contractor bill: cost and VAT debited, TDS and the payable credited.
  contractor_payment a paid contractor bill: payable debited, bank credited.

Accounts come from the posting map (gl_mapping): a salary component's code, else the wildcard for its line type
(*earning, *deduction, *employer_contribution). Every voucher must balance to the paisa before it is saved; a payslip's
own ROUNDING line is posted like any component, so a rounded net balances too.

Exports: CSV (one row per line) and Tally XML (Journal vouchers; ledgers matched by account name, cost centres by name
under the Primary Cost Category). Exporting marks the vouchers exported; voiding one lets it be generated again.
"""
from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date
from decimal import Decimal
from xml.sax.saxutils import escape

from django.db import connection, transaction
from django.db.models import Sum
from django.db.models.functions import Now

from hajiri.core.audit import audit
from hajiri.core.bsdate import bs_month_name
from hajiri.core.errors import BadRequestError, ConflictError, NotFoundError
from hajiri.core.scoping import as_uuid
from hajiri.db.models import (
    ContractorPayment, CostCentre, GlAccount, GlMapping, JournalEntry, JournalLine, PayrollRun, Payslip, PayslipLine,
)

from .defaults import ensure_defaults

ZERO = Decimal('0.00')
CENT = Decimal('0.01')


def q(v) -> Decimal:
    return Decimal(str(v or 0)).quantize(CENT)


class Poster:
    """Resolves posting keys to accounts for one company and collects a voucher's lines."""

    def __init__(self, company_id: str):
        ensure_defaults(company_id)
        self.company_id = company_id
        self.map = {(m['key'], m['role']): m['account_id'] for m in
                    GlMapping.objects.for_company(company_id).values('key', 'role', 'account_id')}
        self.lines: dict[tuple, list[Decimal]] = defaultdict(lambda: [ZERO, ZERO])
        self.missing: set[str] = set()

    def account(self, key: str, role: str, line_type: str | None = None):
        acct = self.map.get((key, role)) or (self.map.get((f'*{line_type}', role)) if line_type else None)
        if acct is None:
            self.missing.add(f'{key} ({role})')
        return acct

    def debit(self, acct, amount: Decimal, cost_centre=None):
        self._post(acct, amount, cost_centre)

    def credit(self, acct, amount: Decimal, cost_centre=None):
        self._post(acct, -amount, cost_centre)

    def _post(self, acct, signed: Decimal, cost_centre):
        if acct is None or signed == 0:
            return
        side = self.lines[(acct, cost_centre)]
        if signed > 0:
            side[0] += signed
        else:
            side[1] += -signed

    def rows(self) -> list[dict]:
        out = []
        for (acct, cc), (dr, cr) in self.lines.items():
            net = q(dr) - q(cr)
            if net == 0:
                continue
            out.append({'account_id': acct, 'cost_centre_id': cc, 'debit': net if net > 0 else ZERO,
                        'credit': -net if net < 0 else ZERO})
        return out


def _next_number(company_id: str, year: int) -> str:
    """JV-<year>-<n>, sequential per company and year (an advisory lock serialises concurrent generation)."""
    with connection.cursor() as cur:
        cur.execute('SELECT pg_advisory_xact_lock(hashtext(%s))', [f'hajiri.jv:{company_id}:{year}'])
    prefix = f'JV-{year}-'
    nums = [int(n.removeprefix(prefix)) for n in JournalEntry.objects.for_company(company_id)
            .filter(number__startswith=prefix).values_list('number', flat=True) if n.removeprefix(prefix).isdigit()]
    return f'{prefix}{(max(nums) if nums else 0) + 1:05d}'


def _save(company_id: str, source_kind: str, source_id, entry_date: date, narration: str, poster: Poster,
          actor_id: str | None) -> JournalEntry:
    if poster.missing:
        raise ConflictError('No account is mapped for ' + ', '.join(sorted(poster.missing))
                            + '. Map them under Accounting, Posting map, then generate again.')
    rows = poster.rows()
    dr = sum((r['debit'] for r in rows), ZERO)
    cr = sum((r['credit'] for r in rows), ZERO)
    if dr != cr:
        raise ConflictError(f'The voucher does not balance (debits {dr}, credits {cr}): {narration}.')
    if not rows:
        raise ConflictError(f'Nothing to post for {narration}.')
    e = JournalEntry.objects.create(company_id=company_id, number=_next_number(company_id, entry_date.year),
                                    source_kind=source_kind, source_id=source_id, entry_date=entry_date,
                                    narration=narration[:300], total=dr, created_by_id=actor_id)
    order = sorted(rows, key=lambda r: (r['credit'] > 0, str(r['account_id']), str(r['cost_centre_id'] or '')))
    JournalLine.objects.bulk_create([JournalLine(entry=e, sort_order=i, **r) for i, r in enumerate(order)])
    return e


def _live(company_id: str, kind: str, source_id) -> bool:
    return JournalEntry.objects.for_company(company_id).filter(source_kind=kind, source_id=source_id) \
        .exclude(status='void').exists()


# ---------------------------------------------------------------- payroll

def _payroll_accrual(company_id: str, run: dict, actor_id: str | None) -> JournalEntry:
    from hajiri.workforce.placement import placements
    end = run['period__end_ad']
    p = Poster(company_id)
    lines = (PayslipLine.objects.for_company(company_id).filter(payslip__run_id=run['id'])
             .exclude(type=PayslipLine.Type.STATISTICAL)
             .values('payslip__employee_id', 'component_code', 'type').annotate(amount=Sum('amount')))
    where = placements(company_id, end)
    net = ZERO
    for ln in lines:
        amt = q(ln['amount'])
        cc = (where.get(str(ln['payslip__employee_id'])) or {}).get('cost_centre_id')
        code, kind = ln['component_code'], ln['type']
        if kind == 'earning':
            p.debit(p.account(code, 'expense', kind), amt, cc)
            net += amt
        elif kind == 'deduction':
            p.credit(p.account(code, 'liability', kind), amt)
            net -= amt
        elif kind == 'employer_contribution':
            p.debit(p.account(code, 'expense', kind), amt, cc)
            p.credit(p.account(code, 'liability', kind), amt)
    p.credit(p.account('NET_PAY', 'liability'), net)
    label = bs_month_name(run['period__bs_year'], run['period__bs_month'])
    kind = '' if run['run_type'] == 'regular' else f" ({run['run_type'].replace('_', ' ')})"
    return _save(company_id, 'payroll_accrual', run['id'], end, f'Payroll {label}{kind}', p, actor_id)


def _payroll_payment(company_id: str, run: dict, actor_id: str | None) -> JournalEntry:
    p = Poster(company_id)
    net = q(Payslip.objects.for_company(company_id).filter(run_id=run['id']).aggregate(x=Sum('net'))['x'])
    p.debit(p.account('NET_PAY', 'liability'), net)
    p.credit(p.account('BANK', 'asset'), net)
    label = bs_month_name(run['period__bs_year'], run['period__bs_month'])
    paid = run['disbursed_at'].date() if run['disbursed_at'] else run['period__end_ad']
    return _save(company_id, 'payroll_payment', run['id'], paid, f'Salary payment {label}', p, actor_id)


# ---------------------------------------------------------------- contractors

def _contractor_label(pay: dict) -> str:
    who = pay.get('contractor__name') or 'contract workers'
    ref = f" bill {pay['invoice_no']}" if pay.get('invoice_no') else ''
    return f'{who}{ref}'


def _contractor_bill(company_id: str, pay: dict, actor_id: str | None) -> JournalEntry:
    p = Poster(company_id)
    cost = q(pay['gross']) + q(pay['service_charge'])
    p.debit(p.account('CONTRACTOR_EXPENSE', 'expense'), cost)
    p.debit(p.account('VAT_INPUT', 'asset'), q(pay['vat']))
    p.credit(p.account('CONTRACTOR_TDS', 'liability'), q(pay['tds']))
    p.credit(p.account('CONTRACTOR_PAYABLE', 'liability'), cost + q(pay['vat']) - q(pay['tds']))
    when = pay['invoice_date'] or pay['period_to']
    return _save(company_id, 'contractor_bill', pay['id'], when, f'Contractor bill: {_contractor_label(pay)}', p, actor_id)


def _contractor_payment(company_id: str, pay: dict, actor_id: str | None) -> JournalEntry:
    p = Poster(company_id)
    amount = q(pay['gross']) + q(pay['service_charge']) + q(pay['vat']) - q(pay['tds'])
    p.debit(p.account('CONTRACTOR_PAYABLE', 'liability'), amount)
    p.credit(p.account('BANK', 'asset'), amount)
    return _save(company_id, 'contractor_payment', pay['id'], pay['paid_on'] or pay['period_to'],
                 f'Contractor payment: {_contractor_label(pay)}', p, actor_id)


# ---------------------------------------------------------------- generate, list, void, export

RUN_FIELDS = ('id', 'run_type', 'status', 'disbursed_at', 'period__bs_year', 'period__bs_month', 'period__end_ad')
PAY_FIELDS = ('id', 'status', 'gross', 'service_charge', 'vat', 'tds', 'invoice_no', 'invoice_date', 'period_to',
              'paid_on', 'contractor__name')


@transaction.atomic
def generate(company_id: str, actor_id: str | None) -> dict:
    """Vouchers for every locked or paid source that has none live yet. Stops at the first source that cannot be
    posted (an unmapped account), so nothing half-done is left; earlier sources in the same call are rolled back."""
    made = defaultdict(int)
    for run in (PayrollRun.objects.for_company(company_id).filter(locked_at__isnull=False)
                .exclude(status='cancelled').order_by('period__start_ad', 'locked_at').values(*RUN_FIELDS)):
        if not _live(company_id, 'payroll_accrual', run['id']):
            _payroll_accrual(company_id, run, actor_id)
            made['payroll_accrual'] += 1
        if run['status'] in ('disbursed', 'filed') and not _live(company_id, 'payroll_payment', run['id']):
            _payroll_payment(company_id, run, actor_id)
            made['payroll_payment'] += 1
    for pay in (ContractorPayment.objects.for_company(company_id).filter(status__in=('approved', 'paid'))
                .order_by('period_to').values(*PAY_FIELDS)):
        if not _live(company_id, 'contractor_bill', pay['id']):
            _contractor_bill(company_id, pay, actor_id)
            made['contractor_bill'] += 1
        if pay['status'] == 'paid' and not _live(company_id, 'contractor_payment', pay['id']):
            _contractor_payment(company_id, pay, actor_id)
            made['contractor_payment'] += 1
    total = sum(made.values())
    if total:
        audit('journals_generate', 'journal_entry', actor_id=actor_id, after=dict(made))
    return {'created': total, 'bySource': dict(made)}


def pending_sources(company_id: str) -> int:
    """How many locked runs, paid runs and contractor bills have no live voucher yet (for the action inbox)."""
    live = {(k, str(s)) for k, s in JournalEntry.objects.for_company(company_id).exclude(status='void')
            .values_list('source_kind', 'source_id')}
    n = 0
    for rid, st in PayrollRun.objects.for_company(company_id).filter(locked_at__isnull=False).exclude(status='cancelled') \
            .values_list('id', 'status'):
        n += ('payroll_accrual', str(rid)) not in live
        n += st in ('disbursed', 'filed') and ('payroll_payment', str(rid)) not in live
    for pid, st in ContractorPayment.objects.for_company(company_id).filter(status__in=('approved', 'paid')) \
            .values_list('id', 'status'):
        n += ('contractor_bill', str(pid)) not in live
        n += st == 'paid' and ('contractor_payment', str(pid)) not in live
    return n


def entry_out(e: JournalEntry, lines: list[dict] | None = None) -> dict:
    out = {'id': str(e.id), 'number': e.number, 'source': e.source_kind, 'sourceLabel': e.get_source_kind_display(),
           'sourceId': str(e.source_id), 'date': e.entry_date.isoformat(), 'narration': e.narration,
           'total': f'{e.total:.2f}', 'status': e.status, 'exportedAt': e.exported_at.isoformat() if e.exported_at else None,
           'voidReason': e.void_reason}
    if lines is not None:
        out['lines'] = lines
    return out


def _lines(company_id: str, entry_ids) -> dict[str, list[dict]]:
    by: dict[str, list[dict]] = defaultdict(list)
    for ln in (JournalLine.objects.for_company(company_id).filter(entry_id__in=entry_ids).order_by('entry_id', 'sort_order')
               .values('entry_id', 'debit', 'credit', 'memo', 'account__code', 'account__name', 'cost_centre__code',
                       'cost_centre__name_en')):
        by[str(ln['entry_id'])].append({
            'accountCode': ln['account__code'], 'accountName': ln['account__name'],
            'costCentre': ln['cost_centre__name_en'], 'costCentreCode': ln['cost_centre__code'],
            'debit': f"{ln['debit']:.2f}", 'credit': f"{ln['credit']:.2f}", 'memo': ln['memo']})
    return by


def list_entries(company_id: str, query: dict) -> list[dict]:
    qs = JournalEntry.objects.for_company(company_id).order_by('-entry_date', '-number')
    if query.get('status') in JournalEntry.Status.values:
        qs = qs.filter(status=query['status'])
    if query.get('source') in JournalEntry.Source.values:
        qs = qs.filter(source_kind=query['source'])
    if query.get('from'):
        qs = qs.filter(entry_date__gte=query['from'])
    if query.get('to'):
        qs = qs.filter(entry_date__lte=query['to'])
    rows = list(qs[:500])
    lines = _lines(company_id, [e.id for e in rows])
    return [entry_out(e, lines.get(str(e.id), [])) for e in rows]


@transaction.atomic
def void_entry(company_id: str, entry_id: str, reason: str, actor_id: str) -> dict:
    e = JournalEntry.objects.for_company(company_id).select_for_update().filter(pk=as_uuid(entry_id)).first()
    if e is None:
        raise NotFoundError('voucher not found')
    if e.status == 'void':
        raise ConflictError('This voucher is already voided.')
    JournalEntry.objects.for_company(company_id).filter(pk=e.pk).update(status='void', void_reason=reason)
    audit('journal_void', 'journal_entry', actor_id=actor_id, row_id=e.id, before={'status': e.status},
          after={'reason': reason, 'number': e.number})
    e.refresh_from_db()
    return entry_out(e)


def _for_export(company_id: str, ids: list[str] | None) -> list[JournalEntry]:
    qs = JournalEntry.objects.for_company(company_id).exclude(status='void').order_by('entry_date', 'number')
    if ids:
        qs = qs.filter(pk__in=[as_uuid(i) for i in ids])
    else:
        qs = qs.filter(status='draft')
    rows = list(qs[:2000])
    if not rows:
        raise BadRequestError('There are no vouchers to export.')
    return rows


def _mark_exported(company_id: str, rows: list[JournalEntry], actor_id: str, fmt: str) -> None:
    JournalEntry.objects.for_company(company_id).filter(pk__in=[e.pk for e in rows], status='draft') \
        .update(status='exported', exported_at=Now(), exported_by_id=actor_id)
    audit('journals_export', 'journal_entry', actor_id=actor_id, after={'format': fmt, 'count': len(rows),
                                                                         'numbers': [e.number for e in rows][:50]})


@transaction.atomic
def export_csv(company_id: str, ids: list[str] | None, actor_id: str) -> tuple[str, str]:
    rows = _for_export(company_id, ids)
    lines = _lines(company_id, [e.id for e in rows])
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator='\r\n')
    w.writerow(['Date', 'Voucher', 'Account code', 'Account', 'Cost centre', 'Debit', 'Credit', 'Narration'])
    for e in rows:
        for ln in lines.get(str(e.id), []):
            w.writerow([e.entry_date.isoformat(), e.number, ln['accountCode'], ln['accountName'], ln['costCentre'] or '',
                        ln['debit'], ln['credit'], e.narration])
    _mark_exported(company_id, rows, actor_id, 'csv')
    return buf.getvalue(), f'journals-{date.today().isoformat()}.csv'


def _amount(v: Decimal) -> str:
    return f'{v:.2f}'


@transaction.atomic
def export_tally(company_id: str, ids: list[str] | None, actor_id: str, company_name: str) -> tuple[str, str]:
    """Tally XML (Import Data → Vouchers). In Tally a debit is a negative amount with ISDEEMEDPOSITIVE Yes. The ledgers
    and cost centres must already exist in Tally with the same names as the accounts and cost centres here."""
    rows = _for_export(company_id, ids)
    lines = _lines(company_id, [e.id for e in rows])
    out = ['<ENVELOPE>', '<HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER>', '<BODY><IMPORTDATA>',
           '<REQUESTDESC><REPORTNAME>Vouchers</REPORTNAME>'
           f'<STATICVARIABLES><SVCURRENTCOMPANY>{escape(company_name)}</SVCURRENTCOMPANY></STATICVARIABLES></REQUESTDESC>',
           '<REQUESTDATA>']
    for e in rows:
        out.append('<TALLYMESSAGE xmlns:UDF="TallyUDF">')
        out.append('<VOUCHER VCHTYPE="Journal" ACTION="Create">')
        out.append(f'<DATE>{e.entry_date:%Y%m%d}</DATE><VOUCHERTYPENAME>Journal</VOUCHERTYPENAME>'
                   f'<VOUCHERNUMBER>{escape(e.number)}</VOUCHERNUMBER><NARRATION>{escape(e.narration)}</NARRATION>')
        for ln in lines.get(str(e.id), []):
            dr = Decimal(ln['debit'])
            amt = -dr if dr > 0 else Decimal(ln['credit'])
            out.append('<ALLLEDGERENTRIES.LIST>'
                       f'<LEDGERNAME>{escape(ln["accountName"])}</LEDGERNAME>'
                       f'<ISDEEMEDPOSITIVE>{"Yes" if dr > 0 else "No"}</ISDEEMEDPOSITIVE>'
                       f'<AMOUNT>{_amount(amt)}</AMOUNT>')
            if ln['costCentre']:
                out.append('<CATEGORYALLOCATIONS.LIST><CATEGORY>Primary Cost Category</CATEGORY>'
                           f'<COSTCENTREALLOCATIONS.LIST><NAME>{escape(ln["costCentre"])}</NAME>'
                           f'<AMOUNT>{_amount(amt)}</AMOUNT></COSTCENTREALLOCATIONS.LIST></CATEGORYALLOCATIONS.LIST>')
            out.append('</ALLLEDGERENTRIES.LIST>')
        out.append('</VOUCHER></TALLYMESSAGE>')
    out.append('</REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>')
    _mark_exported(company_id, rows, actor_id, 'tally')
    return '\n'.join(out), f'tally-journals-{date.today().isoformat()}.xml'


# ---------------------------------------------------------------- chart and map

def accounts(company_id: str) -> list[dict]:
    ensure_defaults(company_id)
    return [{'id': str(a['id']), 'code': a['code'], 'name': a['name'], 'type': a['type'], 'active': a['active']}
            for a in GlAccount.objects.for_company(company_id).order_by('code')
            .values('id', 'code', 'name', 'type', 'active')]


@transaction.atomic
def save_account(company_id: str, body: dict, actor_id: str, account_id: str | None = None) -> dict:
    ensure_defaults(company_id)
    qs = GlAccount.objects.for_company(company_id)
    if qs.filter(code=body['code']).exclude(pk=as_uuid(account_id) if account_id else None).exists():
        raise ConflictError(f"Account code {body['code']} is already used.")
    if account_id:
        a = qs.filter(pk=as_uuid(account_id)).first()
        if a is None:
            raise NotFoundError('account not found')
        qs.filter(pk=a.pk).update(code=body['code'], name=body['name'], type=body['type'], active=body['active'])
        audit('gl_account_update', 'gl_account', actor_id=actor_id, row_id=a.id, after=body)
        a.refresh_from_db()
    else:
        a = GlAccount.objects.create(company_id=company_id, code=body['code'], name=body['name'], type=body['type'],
                                     active=body['active'])
        audit('gl_account_create', 'gl_account', actor_id=actor_id, row_id=a.id, after=body)
    return {'id': str(a.id), 'code': a.code, 'name': a.name, 'type': a.type, 'active': a.active}


def mapping(company_id: str) -> dict:
    """The posting map with every key that needs one: the company's salary components and the fixed keys."""
    from hajiri.db.models import SalaryComponent

    from .defaults import FIXED_KEYS
    ensure_defaults(company_id)
    have = {(m['key'], m['role']): str(m['account_id']) for m in
            GlMapping.objects.for_company(company_id).values('key', 'role', 'account_id')}
    rows = []
    for c in (SalaryComponent.objects.for_company(company_id).exclude(type='statistical').order_by('sort_order', 'code')
              .values('code', 'name_en', 'type')):
        roles = {'earning': ['expense'], 'deduction': ['liability'],
                 'employer_contribution': ['expense', 'liability']}[c['type']]
        for role in roles:
            rows.append({'key': c['code'], 'label': c['name_en'], 'group': c['type'], 'role': role,
                         'accountId': have.get((c['code'], role))})
    rows.append({'key': 'ROUNDING', 'label': 'Payroll rounding', 'group': 'earning', 'role': 'expense',
                 'accountId': have.get(('ROUNDING', 'expense'))})
    for key, label in FIXED_KEYS.items():
        for role in [r for (k, r) in have if k == key] or [{'NET_PAY': 'liability', 'BANK': 'asset',
                                                              'VAT_INPUT': 'asset', 'CONTRACTOR_EXPENSE': 'expense'}
                                                             .get(key, 'liability')]:
            rows.append({'key': key, 'label': label, 'group': 'fixed', 'role': role, 'accountId': have.get((key, role))})
    return {'rows': rows}


@transaction.atomic
def save_mapping(company_id: str, items: list[dict], actor_id: str) -> dict:
    ensure_defaults(company_id)
    ids = {str(a) for a in GlAccount.objects.for_company(company_id).values_list('id', flat=True)}
    for it in items:
        if it['accountId'] and str(it['accountId']) not in ids:
            raise BadRequestError('One of the accounts is not in this company.')
    for it in items:
        qs = GlMapping.objects.for_company(company_id).filter(key=it['key'], role=it['role'])
        if not it['accountId']:
            qs.delete()
        elif qs.exists():
            qs.update(account_id=it['accountId'])
        else:
            GlMapping.objects.create(company_id=company_id, key=it['key'], role=it['role'], account_id=it['accountId'])
    audit('gl_mapping_update', 'gl_mapping', actor_id=actor_id, after={'count': len(items)})
    return mapping(company_id)


def cost_centre_names(company_id: str) -> dict[str, str]:
    return {str(i): n for i, n in CostCentre.objects.for_company(company_id).values_list('id', 'name_en')}
