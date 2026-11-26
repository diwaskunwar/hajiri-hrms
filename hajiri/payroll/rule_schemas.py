"""
What a statutory rule version's value must look like, per rule key. The shapes follow what the payroll engine
reads (engines/payroll/types.py RuleSet: TaxSchedule, TaxDeductionRules, the rate dicts) and what payroll/runs.py and
the reports read for the other keys (bonus.caps, deposit days, proration). A version whose value the engine cannot
use would break every company's pay run, so a bad value is refused when the version is added, and the inventory
command reports stored versions that would fail.

Numbers may be JSON numbers or numeric strings (the engine reads both with Decimal); booleans are not numbers.
Rule keys the engine does not know (a company formula may read them with rule("key")) only need a non-null value.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from hajiri.people.labour import CHECKS as LABOUR_HR_CHECKS

Issue = dict


def _num(v: Any) -> Decimal | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        try:
            d = Decimal(str(v))
        except InvalidOperation:
            return None
    elif isinstance(v, str):
        try:
            d = Decimal(v.strip())
        except InvalidOperation:
            return None
    else:
        return None
    return d if d.is_finite() else None


class _Check:
    def __init__(self) -> None:
        self.issues: list[Issue] = []

    def add(self, path: str, message: str) -> None:
        self.issues.append({'path': f'value.{path}' if path else 'value', 'message': message})

    def obj(self, v: Any, path: str) -> dict | None:
        if not isinstance(v, dict):
            self.add(path, 'must be an object')
            return None
        return v

    def number(self, o: dict, key: str, path: str, *, lo: str | None = '0', hi: str | None = None, required: bool = True,
               integer: bool = False) -> None:
        p = f'{path}.{key}' if path else key
        if key not in o:
            if required:
                self.add(p, 'is required')
            return
        d = _num(o[key])
        if d is None:
            self.add(p, 'must be a number')
            return
        if integer and d != d.to_integral_value():
            self.add(p, 'must be a whole number')
        if lo is not None and d < Decimal(lo):
            self.add(p, f'must be at least {lo}')
        if hi is not None and d > Decimal(hi):
            self.add(p, f'must be at most {hi}')

    def rate(self, o: dict, key: str, path: str, *, required: bool = True) -> None:
        self.number(o, key, path, lo='0', hi='1', required=required)


def _tax_schedule(c: _Check, v: Any) -> None:
    o = c.obj(v, '')
    if o is None:
        return
    c.number(o, 'fiscalYearStart', '', lo='2070', hi='2200', integer=True)
    c.rate(o, 'nonResidentRate', '')
    bands = o.get('bands')
    if not isinstance(bands, dict):
        c.add('bands', 'must be an object with "all" or "single" and "couple" tables')
        return
    tables = {k: bands[k] for k in ('all', 'single', 'couple') if bands.get(k) is not None}
    unknown = [k for k in bands if k not in ('all', 'single', 'couple')]
    if unknown:
        c.add('bands', f"unknown table {unknown[0]} (use all, single, couple)")
    if not tables:
        c.add('bands', 'needs an "all" table, or "single" and "couple" tables')
    for name, rows in tables.items():
        p = f'bands.{name}'
        if not isinstance(rows, list) or not rows:
            c.add(p, 'must be a non-empty list of bands')
            continue
        last = None
        for i, b in enumerate(rows):
            bp = f'{p}.{i}'
            if not isinstance(b, dict):
                c.add(bp, 'must be an object')
                continue
            c.rate(b, 'rate', bp)
            if 'sst' in b and not isinstance(b['sst'], bool):
                c.add(f'{bp}.sst', 'must be true or false')
            up = b.get('upTo', 'missing')
            if up is None:
                if i != len(rows) - 1:
                    c.add(f'{bp}.upTo', 'only the last band can have no ceiling')
                continue
            if up == 'missing':
                c.add(f'{bp}.upTo', 'is required (null for the last band)')
                continue
            d = _num(up)
            if d is None or d <= 0:
                c.add(f'{bp}.upTo', 'must be a positive number or null')
                continue
            if last is not None and d <= last:
                c.add(f'{bp}.upTo', 'band ceilings must increase')
            last = d
        if isinstance(rows[-1], dict) and rows[-1].get('upTo', 'missing') is not None:
            c.add(f'{p}.{len(rows) - 1}.upTo', 'the last band must have no ceiling (null)')


_DEDUCTION_AMOUNTS = ('retirementCap', 'lifePremiumCap', 'healthPremiumCap', 'medicalCreditCap')
_DEDUCTION_RATES = ('retirementFraction', 'disabilityExtraFraction', 'medicalCreditRate', 'femaleRebate')


def _tax_deductions(c: _Check, v: Any) -> None:
    o = c.obj(v, '')
    if o is None:
        return
    for k in _DEDUCTION_AMOUNTS:
        c.number(o, k, '')
    for k in _DEDUCTION_RATES:
        c.rate(o, k, '')
    c.number(o, 'retirementDivisor', '', lo='1')
    c.number(o, 'donationCap', '', required=False)
    c.rate(o, 'donationFraction', '', required=False)
    ra = o.get('remoteArea')
    if not isinstance(ra, dict) or not ra:
        c.add('remoteArea', 'must be an object of area class to amount (A, B, C, D)')
    else:
        for k in ra:
            c.number(ra, k, 'remoteArea')


def _ssf_rates(c: _Check, v: Any) -> None:
    o = c.obj(v, '')
    if o is None:
        return
    c.rate(o, 'employee', '')
    c.rate(o, 'employer', '')
    alloc = o.get('allocation')
    if not isinstance(alloc, dict) or not alloc:
        c.add('allocation', 'must be an object of fund to rate')
    else:
        for k in alloc:
            c.rate(alloc, k, 'allocation')


def _keys(c: _Check, v: Any, *, rates: tuple = (), numbers: tuple = (), lo: str = '0') -> None:
    o = c.obj(v, '')
    if o is None:
        return
    for k in rates:
        c.rate(o, k, '')
    for k in numbers:
        c.number(o, k, '', lo=lo)


def _festival(c: _Check, v: Any) -> None:
    o = c.obj(v, '')
    if o is None:
        return
    c.number(o, 'months', '', hi='12')
    c.number(o, 'defaultBsMonth', '', lo='1', hi='12', integer=True)


def _bonus(c: _Check, v: Any) -> None:
    o = c.obj(v, '')
    if o is None:
        return
    c.rate(o, 'poolRate', '')
    c.rate(o, 'minWorkedFraction', '')
    c.number(o, 'lowPayThreshold', '')
    for k in ('monthsCapLow', 'monthsCapHigh'):
        c.number(o, k, '', integer=True, hi='24')
    c.number(o, 'payWithinMonths', '', integer=True, required=False, hi='24')


def _deposit_days(c: _Check, v: Any) -> None:
    o = c.obj(v, '')
    if o is None:
        return
    c.number(o, 'days', '', lo='1', hi='365', integer=True)
    c.rate(o, 'lateInterest', '', required=False)


def _proration(c: _Check, v: Any) -> None:
    o = c.obj(v, '')
    if o is None:
        return
    allowed = ('bs_calendar_days', 'fixed_30', '26_day')
    if o.get('default') not in allowed:
        c.add('default', f"must be one of {', '.join(allowed)}")
    alts = o.get('alternatives', [])
    if not isinstance(alts, list) or any(a not in allowed for a in alts):
        c.add('alternatives', f"must list some of {', '.join(allowed)}")
    c.number(o, 'hourlyDivisor', '', lo='1', integer=True, required=False)


def _sst_exemptions(c: _Check, v: Any) -> None:
    o = c.obj(v, '')
    if o is None:
        return
    allowed = ('ssf', 'pf', 'none')
    regimes = o.get('regimes')
    if not isinstance(regimes, list) or any(r not in allowed for r in regimes) or len(set(regimes)) != len(regimes):
        c.add('regimes', f"must list some of {', '.join(allowed)} (each once)")
    if not isinstance(o.get('retirementContributors', False), bool):
        c.add('retirementContributors', 'must be true or false')


def _deduction_caps(c: _Check, v: Any) -> None:
    o = c.obj(v, '')
    if o is None:
        return
    c.rate(o, 'recoveryRate', '')
    c.rate(o, 'orderedRate', '')
    for k in ('recoveryCodes', 'orderedCodes', 'afterCodes'):
        codes = o.get(k, [])
        if not isinstance(codes, list) or any(not isinstance(x, str) or not x for x in codes):
            c.add(k, 'must be a list of component codes')


def _working_time(c: _Check, v: Any) -> None:
    """labour.working_time (workforce/working_time.py): the statutory limits the roster warnings use."""
    o = c.obj(v, '')
    if o is None:
        return
    c.number(o, 'dailyHours', '', lo='1', hi='24')
    c.number(o, 'weeklyHours', '', lo='1', hi='168')
    c.number(o, 'otDayMin', '', integer=True, hi='1440')
    c.number(o, 'otWeekMin', '', integer=True, hi='10080')
    c.number(o, 'weeklyRestDays', '', integer=True, hi='7')


def _contractor_tds(c: _Check, v: Any) -> None:
    """contractor.tds (hajiri/contractors/tax.py): TDS by payment category, as fractions. `rate` applies to every payee,
    `vatRegisteredRate` (optional) instead when the payee is VAT-registered, `noPanRate` (optional) instead when the
    payee has no PAN on file. The categories and their rates are the company's statutory reading, confirmed by counsel."""
    o = c.obj(v, '')
    if o is None:
        return
    cats = o.get('categories')
    if not isinstance(cats, dict) or not cats:
        c.add('categories', 'must be an object of categories, e.g. {"service": {"label": "Service fee", "rate": 0.15}}')
        return
    for code, cat in cats.items():
        path = f'categories.{code}'
        if not isinstance(code, str) or not code or len(code) > 40:
            c.add(path, 'a category code is 1 to 40 characters')
            continue
        if not isinstance(cat, dict):
            c.add(path, 'must be an object')
            continue
        if not isinstance(cat.get('label'), str) or not cat['label'].strip():
            c.add(f'{path}.label', 'is required')
        c.rate(cat, 'rate', path)
        c.rate(cat, 'vatRegisteredRate', path, required=False)
        c.rate(cat, 'noPanRate', path, required=False)


CHECKS = {
    'tax.schedule': _tax_schedule,
    'tax.deductions': _tax_deductions,
    'ssf.rates': _ssf_rates,
    'pf.rates': lambda c, v: _keys(c, v, rates=('employee', 'employer', 'gratuity')),
    'ot.multiplier': lambda c, v: _keys(c, v, numbers=('working', 'weekly_off', 'holiday'), lo='1'),
    'festival.allowance': _festival,
    'min_wage': lambda c, v: _keys(c, v, numbers=('basic', 'dearness', 'total', 'daily', 'hourly', 'partTimeHourly')),
    'bonus.caps': _bonus,
    'ssf.deposit_days': _deposit_days,
    'tds.deposit_days': _deposit_days,
    'payroll.proration': _proration,
    'tax.sst_exemptions': _sst_exemptions,
    'labour.final_settlement_days': lambda c, v: _deposit_days(c, v),
    'labour.deduction_caps': _deduction_caps,
    'labour.working_time': _working_time,
    'contractor.tds': _contractor_tds,
    'vat.rate': lambda c, v: _keys(c, v, rates=('rate',)),
    # The Labour Act rules the HR modules read (notice, probation, show-cause, discipline, resignation, retirement).
    **LABOUR_HR_CHECKS,
}


def rule_value_issues(rule_key: str, value: Any) -> list[Issue]:
    """[{path, message}] for a value that payroll could not use; [] when it is fine."""
    if value is None:
        return [{'path': 'value', 'message': 'a rule version needs a value'}]
    c = _Check()
    check = CHECKS.get(rule_key)
    if check:
        check(c, value)
    return c.issues
