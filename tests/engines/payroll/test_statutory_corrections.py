"""Statutory corrections driven by rule data.

- tax.sst_exemptions: with the rule, the 1% social security tax is waived only for the regimes it lists (07's reading:
  the contribution-based SSF). Without it (the recorded TS cases) the old waiver applies: SSF, pf, or any retirement
  contribution.
- tax.deductions with the Finance Act 2083 donation cap of Rs 3,00,000.
"""
from engines.payroll import D, compute_payslip
from engines.payroll.defaults import rules_for_fy
from engines.payroll.fixtures import base_input

READING_07 = {'regimes': ['ssf'], 'retirementContributors': False}
OLD_READING = {'regimes': ['ssf', 'pf'], 'retirementContributors': True}


def emp(**kw):
    return {**base_input()['employee'], **kw}


def payslip(regime, sst=None, declaration=None, rules_over=None):
    rules = {**rules_for_fy(2083), **(rules_over or {})}
    if sst is not None:
        rules['tax.sst_exemptions'] = sst
    over = {'employee': emp(regime=regime), 'rules': rules}
    if declaration:
        over['declaration'] = {**base_input()['declaration'], **declaration}
    return compute_payslip(base_input(**over))


def first_band(r):
    return r['tax']['bands'][0]


def test_with_the_rule_pf_members_pay_the_social_security_tax():
    old = payslip('pf')
    new = payslip('pf', READING_07)
    assert first_band(old)['waived'] is True and first_band(new)['waived'] is False
    # The 1% of the income in the first band is now tax.
    sst = D(first_band(new)['slice']) * D('0.01')
    assert D(first_band(new)['tax']) == sst > 0
    assert D(new['tax']['annualTax']) - D(old['tax']['annualTax']) == sst
    assert D(new['tds']) > D(old['tds'])


def test_ssf_members_keep_the_waiver_and_cit_alone_does_not_give_it():
    assert first_band(payslip('ssf', READING_07))['waived'] is True
    cit = payslip('none', READING_07, declaration={'citMonthly': '2000'})
    assert first_band(cit)['waived'] is False
    # Under the old reading any retirement contribution waived it.
    assert first_band(payslip('none', OLD_READING, declaration={'citMonthly': '2000'}))['waived'] is True


def test_the_old_reading_as_rule_data_gives_the_recorded_result():
    for regime in ('ssf', 'pf', 'none'):
        assert payslip(regime, OLD_READING)['tax'] == payslip(regime)['tax']


def test_the_finance_act_2083_donation_cap_comes_from_the_rule():
    big = {'BASIC': '400000', 'ALLOWANCE': '200000'}
    deductions = {**rules_for_fy(2083)['tax.deductions'], 'donationCap': '300000'}
    base = dict(base=big, declaration={**base_input()['declaration'], 'donation': '300000'})
    old = compute_payslip(base_input(**base))
    new = compute_payslip(base_input(**base, rules={**rules_for_fy(2083), 'tax.deductions': deductions}))
    assert old['tax']['donationDeduction'] == '100000.00'
    assert new['tax']['donationDeduction'] == '300000.00'


CAPS = {'recoveryRate': '0.33', 'recoveryCodes': ['LOAN', 'ADVANCE'], 'orderedRate': '0.50', 'orderedCodes': [],
        'afterCodes': ['CIT']}


def with_loan(emi, caps=CAPS, cit='0'):
    rules = {**rules_for_fy(2083), **({'labour.deduction_caps': caps} if caps else {})}
    return compute_payslip(base_input(rules=rules, loans=[{'id': 'L1', 'emi': emi, 'remaining': '500000'}],
                                      declaration={**base_input()['declaration'], 'citMonthly': cit}))


def test_recoveries_over_the_labour_rules_cap_are_flagged_not_cut():
    """labour.deduction_caps (Labour Rules 2075 Rule 19): recoveries above 33% of the pay left after CIT are flagged for
    the reviewer; the deduction itself is unchanged."""
    over = with_loan('25000')                          # gross 60,000: 33% is 19,800
    assert 'DeductionCapExceeded:recovery' in over['flags']
    assert next(x for x in over['lines'] if x['code'] == 'LOAN')['amount'] == '25000.00'
    note = next(e['text'] for e in over['explain'] if e['code'] == 'DEDUCTION_CAP')
    assert '25000.00' in note and '33%' in note and 'Rule 19' in note
    assert 'DeductionCapExceeded:recovery' not in with_loan('19000')['flags']
    # Without the rule (the recorded cases) nothing is flagged and the payslip is the same.
    plain = with_loan('25000', caps=None)
    assert 'DeductionCapExceeded:recovery' not in plain['flags']
    assert plain['lines'] == over['lines']


def test_the_cap_is_worked_out_after_cit():
    # 19,000 is under 33% of 60,000 but over 33% of 60,000 - 5,000 CIT (18,150).
    assert 'DeductionCapExceeded:recovery' in with_loan('19000', cit='5000')['flags']
