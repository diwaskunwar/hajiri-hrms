"""
VAT and TDS on a contractor payment, from the approved statutory rule versions in force on the payment's last day
(hajiri/payroll/rules.py, approved by two platform administrators as every statutory rule is):

- vat.rate: {"rate": 0.13} as a fraction. VAT is added for a VAT-registered contractor.
- contractor.tds: {"categories": {"<code>": {"label", "rate", "vatRegisteredRate"?, "noPanRate"?}}} as fractions. TDS
  is withheld on the amount before VAT at the rate of the payment's category (the contractor's own unless the payment
  names another): `noPanRate` when the payee has no PAN on file, else `vatRegisteredRate` for a VAT-registered payee,
  else `rate`.

Nothing here ships a rate: which categories apply and at what rates is the company's statutory reading, to be
confirmed by a Nepal-qualified professional before the versions are approved. Without an approved version the payment
carries no VAT or TDS and says so (a warning, never silent).
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from hajiri.payroll.rules import approved_value

CENT = Decimal('0.01')


def D(v) -> Decimal:
    if isinstance(v, Decimal):
        return v
    return Decimal(str(v))


def q2(v) -> Decimal:
    return D(v).quantize(CENT, rounding=ROUND_HALF_UP)


def pct(rate: Decimal | None) -> str | None:
    """0.015 -> '1.5'."""
    if rate is None:
        return None
    return format((rate * 100).normalize(), 'f')


def tds_categories(on) -> list[dict]:
    """The TDS categories of the approved contractor.tds version in force on a date: [{code, label, rate, ...}]."""
    rule = approved_value('contractor.tds', on) or {}
    out = []
    for code, cat in sorted(((rule.get('categories') or {}).items())):
        if isinstance(cat, dict):
            out.append({'code': code, 'label': cat.get('label') or code, 'rate': pct(D(cat['rate'])) if 'rate' in cat else None,
                        'vatRegisteredRate': pct(D(cat['vatRegisteredRate'])) if 'vatRegisteredRate' in cat else None,
                        'noPanRate': pct(D(cat['noPanRate'])) if 'noPanRate' in cat else None})
    return out


def compute(*, payee: dict, before_vat: Decimal, category: str | None, on) -> dict:
    """VAT and TDS for `before_vat` (gross plus service charge). `payee`: {'pan', 'vat_registered'} (an empty dict for
    a wage sheet, which has neither). Returns {'vat', 'tds', 'net', 'tax': what was applied and why, 'issues': warnings}."""
    issues: list[dict] = []
    tax: dict = {'on': str(on)}
    vat = Decimal(0)
    if payee.get('vat_registered'):
        rule = approved_value('vat.rate', on)
        if rule and rule.get('rate') is not None:
            rate = D(rule['rate'])
            vat = q2(before_vat * rate)
            tax['vatRate'] = pct(rate)
        else:
            issues.append({'level': 'warn', 'code': 'no_vat_rule',
                           'message': 'No approved VAT rate is in force, so no VAT was added. A platform administrator '
                                      'adds the vat.rate rule and a second one approves it.'})
    tds = Decimal(0)
    if category:
        rule = approved_value('contractor.tds', on) or {}
        cat = (rule.get('categories') or {}).get(category)
        if not rule:
            issues.append({'level': 'warn', 'code': 'no_tds_rule',
                           'message': 'No approved TDS rule for contractor payments is in force, so no TDS was withheld.'})
        elif not isinstance(cat, dict):
            issues.append({'level': 'warn', 'code': 'unknown_tds_category',
                           'message': f'The TDS category "{category}" is not in the approved TDS rule, so no TDS was withheld.'})
        else:
            if not payee.get('pan') and cat.get('noPanRate') is not None:
                rate, why = D(cat['noPanRate']), 'no PAN on file'
            elif payee.get('vat_registered') and cat.get('vatRegisteredRate') is not None:
                rate, why = D(cat['vatRegisteredRate']), 'VAT-registered'
            else:
                rate, why = D(cat['rate']), None
            tds = q2(before_vat * rate)
            tax.update({'tdsRate': pct(rate), 'tdsCategory': category, 'tdsLabel': cat.get('label') or category,
                        'tdsBasis': why})
    elif payee:
        issues.append({'level': 'warn', 'code': 'no_tds_category',
                       'message': 'No TDS category is set for this contractor or payment, so no TDS was withheld.'})
    if payee and not payee.get('pan'):
        issues.append({'level': 'warn', 'code': 'no_pan', 'message': 'This contractor has no PAN on file.'})
    return {'vat': vat, 'tds': tds, 'net': q2(before_vat + vat - tds), 'tax': tax, 'issues': issues}
