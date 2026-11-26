"""Engine inputs added for the payroll exceptions. None of them is present
in the recorded TS cases, which stay byte-for-byte identical (test_parity, test_golden)."""
from engines.payroll import DEFAULT_COMPONENTS, compute_payslip
from engines.payroll.fixtures import base_input


def line(r, code):
    return next((ln['amount'] for ln in r['lines'] if ln['code'] == code), None)


def reversible(*codes):
    return [{**c, 'allowNegative': True} if c['code'] in codes else c for c in DEFAULT_COMPONENTS]


def test_one_time_inputs_on_ot_festival_and_leave_encashment_are_paid():
    r = compute_payslip(base_input(inputs=[{'code': 'OT', 'amount': '1200'}, {'code': 'FESTIVAL', 'amount': '500'},
                                           {'code': 'LEAVE_ENCASH', 'amount': '800'}]))
    assert (line(r, 'OT'), line(r, 'FESTIVAL'), line(r, 'LEAVE_ENCASH')) == ('1200.00', '500.00', '800.00')
    assert r['gross'] == '62500.00'
    # Added to the computed amount when there is one: 10 h x 40,000/208 x 1.5 = 2,885 plus 115.
    both = compute_payslip(base_input(attendance={'otHours': '10'}, inputs=[{'code': 'OT', 'amount': '115'}]))
    assert line(both, 'OT') == '3000.00'
    assert next(ln for ln in both['lines'] if ln['code'] == 'OT')['basis']['inputs'] == '115.00'


def test_negative_lines_only_where_the_component_allows_them():
    neg = [{'code': 'ARREARS', 'amount': '-5000'}]
    dropped = compute_payslip(base_input(inputs=neg))
    assert line(dropped, 'ARREARS') is None and 'NegativeAmount:ARREARS' in dropped['flags']
    kept = compute_payslip(base_input(components=reversible('ARREARS'), inputs=neg))
    assert line(kept, 'ARREARS') == '-5000.00'
    assert kept['gross'] == '55000.00'
    # Taxable pay goes down by the reversal too (60,000 - 5,000 + employer SSF 8,000).
    assert kept['taxable'] == '63000.00'
    assert 'NegativeAmount:ARREARS' not in kept['flags']


def test_arrears_basic_carries_the_statutory_shares():
    arrears = base_input(base={}, inputs=[{'code': 'ARREARS', 'amount': '2580.65'}], extras={'arrearsBasic': '2580.65'})
    r = compute_payslip(arrears)
    assert line(r, 'SSF_EE') == '284.00' and line(r, 'SSF_ER') == '516.00'
    # The SSF fund allocation follows the same basic.
    assert r['ssfAllocation'] and all(float(v) > 0 for v in r['ssfAllocation'].values())
    without = compute_payslip(base_input(base={}, inputs=[{'code': 'ARREARS', 'amount': '2580.65'}]))
    assert line(without, 'SSF_EE') is None


def test_settlement_basic_works_out_the_items_without_salary_lines():
    r = compute_payslip(base_input(base={}, attendance={'paidDays': '0', 'otHours': '3'},
                                   extras={'settlementBasic': '31200', 'leaveEncashDays': '10', 'forceFestivalAllowance': True,
                                           'monthsOfServiceInFy': 6, 'isFinalSettlement': True, 'deductFullTaxNow': True}))
    assert line(r, 'BASIC') is None and line(r, 'SSF_EE') is None
    assert line(r, 'LEAVE_ENCASH') == '10064.52'   # 10 x 31,200 / 31
    assert line(r, 'FESTIVAL') == '15600.00'       # 31,200 x 6/12
    assert line(r, 'OT') == '675.00'               # 3 h x 31,200/208 x 1.5
