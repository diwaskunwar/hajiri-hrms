"""Finance end to end over the API, on a locked pay run built row by row: journal vouchers (balanced, split by cost
centre, idempotent, voidable, exported to Tally and CSV), bank files with maker-checker release, the statutory register
with deposits, the e-TDS worksheet, and the action inbox."""
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from engines.bs_calendar import bs_month_bounds
from hajiri.core.crypto import field_cipher
from hajiri.db.models import (
    BankFile, CostCentre, Employee, EmployeeAssignment, JournalEntry, PayrollPeriod, PayrollRun, Payslip, PayslipLine,
)
from tests.core.fixtures import bearer

pytestmark = pytest.mark.django_db

Y, M = 2083, 8          # Mangsir 2083


def _api(client, method, path, who, body=None):
    fn = getattr(client, method)
    if body is not None:
        return fn(f'/api/v1{path}', body, content_type='application/json', **bearer(who.token))
    return fn(f'/api/v1{path}', **bearer(who.token))


def _slip(run, employee_id, lines, tds):
    gross = sum(a for c, t, a in lines if t == 'earning')
    ded = sum(a for c, t, a in lines if t == 'deduction')
    er = sum(a for c, t, a in lines if t == 'employer_contribution')
    s = Payslip.objects.create(run=run, employee_id=employee_id, inputs_snapshot={}, bs_days_in_month=30, paid_days=30,
                               gross=gross, taxable=gross, tds=tds, employer_statutory=er, total_deductions=ded,
                               net=gross - ded)
    PayslipLine.objects.bulk_create([PayslipLine(payslip=s, component_code=c, type=t, name_en=c, amount=a)
                                     for c, t, a in lines])
    return s


@pytest.fixture
def world(demo, login_as):
    c = demo['company_id']
    b = bs_month_bounds(Y, M)
    period = PayrollPeriod.objects.create(company_id=c, bs_year=Y, bs_month=M, start_ad=b['startAd'], end_ad=b['endAd'],
                                          days=b['days'])
    run = PayrollRun.objects.create(company_id=c, period=period, status='locked',
                                    locked_at=datetime(2026, 12, 20, tzinfo=timezone.utc))
    plant = CostCentre.objects.create(company_id=c, code='PLANT', name_en='Plant')
    EmployeeAssignment.objects.filter(employee_id=demo['sita']).update(cost_centre=plant)
    _slip(run, demo['sita'], [('BASIC', 'earning', Decimal('50000')), ('OT', 'earning', Decimal('2000')),
                              ('SSF_EE', 'deduction', Decimal('5500')), ('TDS', 'deduction', Decimal('1000')),
                              ('SSF_ER', 'employer_contribution', Decimal('10000'))], Decimal('1000'))
    _slip(run, demo['ram'], [('BASIC', 'earning', Decimal('30000')), ('SSF_EE', 'deduction', Decimal('3300')),
                             ('LOAN', 'deduction', Decimal('2000')),
                             ('SSF_ER', 'employer_contribution', Decimal('6000'))], Decimal('0'))
    acct = '01234567890123'
    Employee.objects.filter(pk=demo['sita']).update(
        bank_code='NABIL', bank_branch='Kamaladi', bank_account_last4=acct[-4:],
        bank_account_enc=field_cipher().encrypt(acct, f"employee:{demo['sita']}:bank"))
    return {'run': run, 'plant': plant, 'acct': acct, 'hr': login_as(['hr']), 'hr2': login_as(['hr']),
            'payroll': login_as(['payroll_admin']), 'emp': login_as(['employee'], employee_id=demo['sita'])}


def _lines(entry):
    return {(ln['accountCode'], ln['costCentreCode']): (Decimal(ln['debit']), Decimal(ln['credit'])) for ln in entry['lines']}


def test_payroll_accrual_voucher_balances_and_splits_by_cost_centre(client, world):
    r = _api(client, 'post', '/finance/journals/generate', world['hr'])
    assert r.status_code == 200, r.content
    assert r.json()['bySource'] == {'payroll_accrual': 1}
    entry = _api(client, 'get', '/finance/journals', world['hr']).json()['entries'][0]
    lines = _lines(entry)
    assert lines[('5100', 'PLANT')] == (Decimal('50000.00'), 0)          # Sita's basic, her cost centre
    assert lines[('5100', None)] == (Decimal('30000.00'), 0)             # Ram has none
    assert lines[('5110', 'PLANT')] == (Decimal('2000.00'), 0)
    assert lines[('5200', 'PLANT')][0] == Decimal('10000.00') and lines[('5200', None)][0] == Decimal('6000.00')
    assert lines[('2110', None)] == (0, Decimal('1000.00'))              # TDS payable
    assert lines[('2120', None)] == (0, Decimal('24800.00'))             # SSF 5,500 + 3,300 + 10,000 + 6,000
    assert lines[('1200', None)] == (0, Decimal('2000.00'))              # loan recovered
    assert lines[('2100', None)] == (0, Decimal('70200.00'))             # net pay 45,500 + 24,700
    assert sum(d for d, _ in lines.values()) == sum(c for _, c in lines.values()) == Decimal(entry['total'])
    assert entry['narration'] == 'Payroll Mangsir 2083'
    # Idempotent: nothing new while it is live.
    assert _api(client, 'post', '/finance/journals/generate', world['hr']).json()['created'] == 0
    assert _api(client, 'get', '/finance/journals', world['hr']).json()['pending'] == 0


def test_void_lets_a_voucher_be_made_again_and_payment_follows_disbursement(client, world):
    _api(client, 'post', '/finance/journals/generate', world['hr'])
    entry = _api(client, 'get', '/finance/journals', world['hr']).json()['entries'][0]
    r = _api(client, 'post', f"/finance/journals/{entry['id']}/void", world['hr'], {'reason': 'Wrong cost centre'})
    assert r.json()['entry']['status'] == 'void'
    assert _api(client, 'post', '/finance/journals/generate', world['hr']).json()['created'] == 1
    PayrollRun.objects.filter(pk=world['run'].pk).update(status='disbursed', disbursed_at=datetime(2026, 12, 22, tzinfo=timezone.utc))
    assert _api(client, 'post', '/finance/journals/generate', world['hr']).json()['bySource'] == {'payroll_payment': 1}
    pay = next(e for e in _api(client, 'get', '/finance/journals', world['hr']).json()['entries']
               if e['source'] == 'payroll_payment')
    assert _lines(pay) == {('2100', None): (Decimal('70200.00'), 0), ('1100', None): (0, Decimal('70200.00'))}
    assert pay['date'] == '2026-12-22'


def test_unmapped_component_stops_generation(client, world, demo):
    from hajiri.db.models import GlMapping
    _api(client, 'get', '/finance/accounts', world['hr'])               # seeds the defaults
    GlMapping.objects.filter(company_id=demo['company_id'], key__in=('LOAN', '*deduction')).delete()
    r = _api(client, 'post', '/finance/journals/generate', world['hr'])
    assert r.status_code == 409 and 'LOAN' in r.json()['error']
    assert not JournalEntry.objects.exists()


def test_tally_and_csv_exports(client, world):
    _api(client, 'post', '/finance/journals/generate', world['hr'])
    r = _api(client, 'post', '/finance/journals/export', world['hr'], {'format': 'tally'})
    assert r.status_code == 200 and r['Content-Type'].startswith('application/xml')
    root = ET.fromstring(r.content)
    voucher = root.find('.//VOUCHER')
    assert voucher.get('VCHTYPE') == 'Journal' and voucher.findtext('VOUCHERNUMBER').startswith('JV-')
    entries = voucher.findall('ALLLEDGERENTRIES.LIST')
    amounts = [Decimal(e.findtext('AMOUNT')) for e in entries]
    assert sum(amounts) == 0                                             # Tally: debits negative, credits positive
    salaries = [e for e in entries if e.findtext('LEDGERNAME') == 'Salaries and wages']
    assert any(e.findtext('ISDEEMEDPOSITIVE') == 'Yes' and e.find('.//COSTCENTREALLOCATIONS.LIST/NAME') is not None
               for e in salaries)
    assert JournalEntry.objects.get().status == 'exported'
    # Nothing left to export by default; a chosen voucher can be exported again as CSV.
    assert _api(client, 'post', '/finance/journals/export', world['hr'], {'format': 'csv'}).status_code == 400
    eid = str(JournalEntry.objects.get().id)
    csv = _api(client, 'post', '/finance/journals/export', world['hr'], {'format': 'csv', 'ids': [eid]}).content.decode()
    assert csv.splitlines()[0].startswith('Date,Voucher,Account code') and 'TDS payable' in csv


def test_bank_file_needs_a_second_person_and_is_stored_encrypted(client, world):
    fmt = _api(client, 'get', '/finance/bank-formats', world['payroll']).json()['formats'][0]
    r = _api(client, 'post', '/finance/bank-files', world['payroll'], {'runId': str(world['run'].id), 'formatId': fmt['id']})
    assert r.status_code == 201, r.content
    f = r.json()['file']
    assert f['rows'] == 1 and f['total'] == '45500.00'
    assert [i['reason'] for i in f['issues']] == ['No bank account on record']            # Ram
    assert world['acct'] not in BankFile.objects.get().content
    assert _api(client, 'get', f"/finance/bank-files/{f['id']}/download", world['payroll']).status_code == 409
    assert _api(client, 'post', f"/finance/bank-files/{f['id']}/approve", world['payroll']).status_code == 403
    assert _api(client, 'post', f"/finance/bank-files/{f['id']}/approve", world['hr']).json()['file']['status'] == 'approved'
    body = _api(client, 'get', f"/finance/bank-files/{f['id']}/download", world['payroll']).content.decode()
    assert body.splitlines()[0] == 'S.N.,Account Number,Account Name,Amount,Bank,Branch,Remarks'
    assert f"1,{world['acct']},Sita Sharma,45500.00,NABIL,Kamaladi,Salary Mangsir 2083" in body


def test_statutory_register_and_deposits(client, world):
    reg = _api(client, 'get', '/finance/statutory?fy=2083', world['hr']).json()
    mangsir = next(m for m in reg['months'] if m['bsMonth'] == M)
    kinds = {k['kind']: k for k in mangsir['kinds']}
    assert kinds['tds']['payable'] == '1000.00' and kinds['ssf']['payable'] == '24800.00'
    assert kinds['pf']['status'] == 'nothing'
    assert mangsir['dueOn'] == '2027-01-09'                              # 25 Poush 2083
    r = _api(client, 'post', '/finance/statutory/deposits', world['hr'], {
        'bsYear': Y, 'bsMonth': M, 'kind': 'tds', 'amount': '1000.00', 'depositedOn': '2027-01-05', 'reference': 'IRD-778'})
    assert r.status_code == 201
    mangsir = next(m for m in _api(client, 'get', '/finance/statutory?fy=2083', world['hr']).json()['months']
                   if m['bsMonth'] == M)
    assert {k['kind']: k['status'] for k in mangsir['kinds']}['tds'] == 'deposited'
    assert _api(client, 'post', '/finance/statutory/deposits', world['hr'], {
        'bsYear': Y, 'bsMonth': M, 'kind': 'ssf', 'amount': '0', 'depositedOn': '2027-01-05', 'reference': 'x'}).status_code == 400


def test_etds_worksheet(client, world):
    r = _api(client, 'get', f'/finance/statutory/etds.csv?bsYear={Y}&bsMonth={M}', world['hr'])
    assert r.status_code == 200
    lines = r.content.decode().splitlines()
    assert lines[0].startswith('S.N.,PAN,Name') and any('Sita Sharma' in ln and '1000.00' in ln for ln in lines)


def test_inbox_lists_what_each_person_can_act_on(client, world):
    fmt = _api(client, 'get', '/finance/bank-formats', world['payroll']).json()['formats'][0]
    _api(client, 'post', '/finance/bank-files', world['payroll'], {'runId': str(world['run'].id), 'formatId': fmt['id']})
    kinds = {i['kind'] for i in _api(client, 'get', '/dashboard/inbox', world['hr']).json()['items']}
    assert {'bank_file', 'journals'} <= kinds
    maker = {i['kind'] for i in _api(client, 'get', '/dashboard/inbox', world['payroll']).json()['items']}
    assert 'bank_file' not in maker and 'journals' in maker              # nobody approves their own file
    emp = _api(client, 'get', '/dashboard/inbox', world['emp'])
    assert emp.status_code == 200 and not {'bank_file', 'journals', 'deadline'} & {i['kind'] for i in emp.json()['items']}


def test_employees_cannot_reach_finance(client, world):
    for path in ('/finance/accounts', '/finance/journals', '/finance/bank-files', '/finance/statutory', '/finance/calendar'):
        assert _api(client, 'get', path, world['emp']).status_code == 403
