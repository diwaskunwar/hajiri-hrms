"""The 26-day basis for joiners and leavers.

Days outside employment are calendar days, so they count as their calendar share of the month; only the unpaid days
inside employment are worth 1/26 each. The correction needs the employedDays input, which the recorded TS cases do not
have, so they keep the old arithmetic (test_parity)."""
from engines.payroll import D, compute_payslip, payable_fraction
from engines.payroll.fixtures import base_input
from engines.payroll.numeric import to_fixed

P32 = {'bsYear': 2083, 'bsMonth': 3, 'daysInMonth': 32, 'fiscalYearStart': 2082, 'monthIndexInFy': 12}


def f(paid, dim, basis, employed=None):
    return to_fixed(payable_fraction(D(paid), dim, basis, None if employed is None else D(employed)), 4)


def test_a_joiner_on_the_26_day_basis_is_paid_the_calendar_share_of_the_month():
    assert f(5, 32, '26_day', employed=5) == '0.1563'      # was 0: (26 - 27) / 26
    assert f(10, 32, '26_day', employed=10) == '0.3125'    # was 0.1538: (26 - 22) / 26
    assert f(5, 32, '26_day') == '0.0000'                  # without the input: the recorded arithmetic
    assert f(10, 32, '26_day') == '0.1538'


def test_unpaid_days_inside_employment_are_still_one_twenty_sixth_each():
    assert f(8, 32, '26_day', employed=10) == '0.2356'     # 10/32 - 2/26
    assert f(0, 32, '26_day', employed=3) == '0.0000'      # never below zero
    # A full month gives (26 - unpaid) / 26, exactly as before.
    for paid in ('32', '30', '26.5', '20', '6'):
        assert f(paid, 32, '26_day', employed=32) == f(paid, 32, '26_day')
    assert f(30, 30, '26_day', employed=30) == '1.0000'


def test_the_other_bases_ignore_the_input():
    for basis in ('bs_calendar_days', 'fixed_30'):
        for paid, employed in (('10', '10'), ('8', '10'), ('32', '32')):
            assert f(paid, 32, basis, employed=employed) == f(paid, 32, basis)


def test_the_payslip_explains_the_partial_month():
    att = {'paidDays': '8', 'lopDays': '2', 'otHours': '0', 'employedDays': '10'}
    r = compute_payslip(base_input(period=P32, base={'BASIC': '52000'}, attendance=att, policy={'prorationBasis': '26_day'}))
    basic = next(ln for ln in r['lines'] if ln['code'] == 'BASIC')
    assert basic['amount'] == '12250.00'                   # 52000 × (10/32 - 2/26)
    assert basic['basis']['prorated']['employedDays'] == '10.00'
    text = next(e['text'] for e in r['explain'] if e['code'] == 'BASIC')
    assert text == '52000.00 × (10.00/32 days employed − 2.00/26 unpaid) = 12250.00'
    # A full month keeps the old explanation.
    full = compute_payslip(base_input(period=P32, base={'BASIC': '52000'}, policy={'prorationBasis': '26_day'},
                                      attendance={'paidDays': '30', 'lopDays': '2', 'otHours': '0', 'employedDays': '32'}))
    assert next(e['text'] for e in full['explain'] if e['code'] == 'BASIC') == '52000.00 × 30.00/26 paid days = 48000.00'
