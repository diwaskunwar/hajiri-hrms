"""Statutory rule versions resolved by date (port of payroll/rules.ts)."""
from __future__ import annotations

from django.db.models import Q

from hajiri.core.errors import BadRequestError
from hajiri.db.models import RuleVersion
from hajiri.people.labour import KEYS as LABOUR_HR_KEYS

REQUIRED = ['tax.schedule', 'tax.deductions', 'ssf.rates', 'pf.rates', 'ot.multiplier', 'festival.allowance', 'min_wage']
STATUTORY_KEYS = frozenset({'tax.schedule', 'tax.deductions', 'ssf.rates', 'pf.rates', 'ot.multiplier', 'festival.allowance',
                            'min_wage', 'bonus.caps', 'ssf.deposit_days', 'tds.deposit_days', 'tax.sst_exemptions',
                            'labour.final_settlement_days', 'labour.deduction_caps', 'labour.working_time',
                            # Contractor payments (hajiri/contractors/tax.py): TDS on payments to contractors, and VAT.
                            'contractor.tds', 'vat.rate'}) | LABOUR_HR_KEYS


def rules_in_force(as_of_ad):
    """Rule versions whose validity covers the date (rule versions are jurisdiction-wide, not per company)."""
    return RuleVersion.objects.filter(Q(valid_to_ad__isnull=True) | Q(valid_to_ad__gte=as_of_ad), valid_from_ad__lte=as_of_ad)


def approved_in_force(as_of_ad):
    """The versions payroll may use on a date: in force AND approved by a platform administrator (or shipped, or
    approved by the migration that introduced approval). A pending version is never used."""
    return rules_in_force(as_of_ad).filter(approved_at__isnull=False)


def approved_value(rule_key: str, as_of_ad):
    """The value of the newest approved version of one rule in force on a date, or None (optional rules such as
    labour.final_settlement_days, which payroll uses only when a platform administrator has approved them)."""
    row = (approved_in_force(str(as_of_ad)).filter(jurisdiction='NP', rule_key=rule_key)
           .order_by('-valid_from_ad', '-created_at').values('value').first())
    return row['value'] if row else None


def pending_in_force(as_of_ad) -> list[dict]:
    """Versions that would be in force on the date but are not approved, so payroll ignores them (preflight warns)."""
    return list(rules_in_force(str(as_of_ad)).filter(approved_at__isnull=True, jurisdiction='NP')
                .order_by('rule_key', 'valid_from_ad').values('id', 'rule_key', 'valid_from_ad'))


def resolve_rules(as_of_ad: str) -> tuple[dict, list[str]]:
    """Every rule as of a date: the newest APPROVED version whose validity covers it. Returns (rules, ids)."""
    newest = (approved_in_force(str(as_of_ad)).filter(jurisdiction='NP')
              .order_by('rule_key', '-valid_from_ad', '-created_at').distinct('rule_key').values('id', 'rule_key', 'value'))
    rules: dict = {}
    ids: list[str] = []
    for row in newest:
        rules[row['rule_key']] = row['value']
        ids.append(str(row['id']))
    missing = [k for k in REQUIRED if k not in rules]
    if missing:
        raise BadRequestError(f"statutory rules missing for {as_of_ad}: {', '.join(missing)} (run seed_defaults, or add rule "
                              "versions and have a second platform administrator approve them)")
    return rules, ids
