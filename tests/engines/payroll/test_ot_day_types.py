"""Overtime by day type and the night premium.

- otMinutesByDayType: each day type's minutes are paid at its ot.multiplier; minutes are grouped by multiplier before
  they become hours, so with one rate for every day type the amount and text are the single-rate ones;
- nightOt: hourly basic x the recorded rate for each night overtime hour, in the OT line;
- without either input (the recorded cases) nothing changes.
"""
import pytest

from engines.payroll import D, PayrollError, compute_payslip
from engines.payroll.defaults import rules_for_fy
from engines.payroll.fixtures import base_input
from engines.payroll.numeric import rupee

HOURLY = D('40000') / D('208')   # base_input: BASIC 40,000, divisor 208


def ot(attendance, multipliers=None, eligible=True):
    rules = rules_for_fy(2083)
    if multipliers:
        rules = {**rules, 'ot.multiplier': multipliers}
    r = compute_payslip(base_input(rules=rules, attendance=attendance, employee={'otEligible': eligible}))
    lines = [x for x in r['lines'] if x['code'] == 'OT']
    text = next((e['text'] for e in r['explain'] if e['code'] == 'OT'), None)
    return (lines[0] if lines else None), text


HOLIDAY_2 = {'working': '1.5', 'weekly_off': '1.5', 'holiday': '2.0'}


def test_holiday_overtime_is_paid_at_the_holiday_rate():
    line, text = ot({'otHours': '6.00', 'otMinutesByDayType': {'working': 120, 'holiday': 240}}, HOLIDAY_2)
    assert line['amount'] == f"{rupee(D(2) * HOURLY * D('1.5') + D(4) * HOURLY * D('2.0')):.2f}"
    assert line['basis']['byMultiplier'] == [{'hours': '2.00', 'multiplier': '1.50'}, {'hours': '4.00', 'multiplier': '2.00'}]
    assert line['basis']['minutesByDayType'] == {'working': 120, 'holiday': 240}
    assert '2.00 h × (basic 40000.00 ÷ 208) × 1.50 + 4.00 h × (basic 40000.00 ÷ 208) × 2.00' in text
    # Before: every hour at the working rate.
    old, _ = ot({'otHours': '6.00'}, HOLIDAY_2)
    assert D(line['amount']) > D(old['amount'])


def test_one_rate_for_every_day_type_pays_exactly_as_before():
    # 20 + 20 minutes: rounding each to 0.33 h would pay 0.66 h; grouped first, 40 minutes are 0.67 h as before.
    split, split_text = ot({'otHours': '0.67', 'otMinutesByDayType': {'working': 20, 'weekly_off': 20}})
    single, single_text = ot({'otHours': '0.67'})
    assert split['amount'] == single['amount'] and split_text == single_text


def test_the_night_premium_is_paid_on_night_overtime_hours():
    line, text = ot({'otHours': '2.00', 'nightOt': [{'minutes': 60, 'rate': '0.2500'}, {'minutes': 30, 'rate': '0.25'}]})
    assert line['amount'] == f"{rupee(D(2) * HOURLY * D('1.5') + D('1.5') * HOURLY * D('0.25')):.2f}"
    assert line['basis']['nightPremium'] == [{'hours': '1.50', 'rate': '0.25'}]
    assert 'night premium 1.50 h × (basic 40000.00 ÷ 208) × 0.25' in text and 'company policy' in text
    # A zero rate or no minutes is no premium.
    assert ot({'otHours': '2.00', 'nightOt': [{'minutes': 60, 'rate': '0'}]})[0]['amount'] == ot({'otHours': '2.00'})[0]['amount']


def test_inputs_that_do_not_add_up_are_refused_and_ineligible_staff_get_no_overtime():
    with pytest.raises(PayrollError, match='does not add up'):
        ot({'otHours': '3.00', 'otMinutesByDayType': {'working': 60, 'holiday': 60}})
    assert ot({'otHours': '2.00', 'otMinutesByDayType': {'holiday': 120}, 'nightOt': [{'minutes': 60, 'rate': '0.25'}]},
              eligible=False) == (None, None)
