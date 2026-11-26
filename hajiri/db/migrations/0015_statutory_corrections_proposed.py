"""
Statutory corrections and labour rules proposed for review. On an install that already has rule versions, this adds the
versions below, all PENDING. A migration
never approves them: a platform administrator reviews and approves each in Payroll setup > Tax & SSF rules (or
`manage.py statutory_rules approve`).

- tax.sst_exemptions from 2025-07-17: the 1% social security tax is waived only for the contribution-based SSF. Until
  it is approved, payroll keeps the old waiver (SSF, the pf regime and any retirement contributor), so nobody's pay
  changes on upgrade.
- tax.deductions from 2026-07-17 (FY 2083/84): the version in force on that date with the donation cap raised to
  Rs 3,00,000 (Finance Act 2083). Once approved it supersedes that version, which then ends on 2026-07-16.
- labour.final_settlement_days (Labour Act Sec 148, 15 days) and labour.deduction_caps (Labour Rules Rule 19): new rules
  that only add warnings and flags; until approved, payroll shows neither.

Pre-flight lists every pending version. Each proposal gets an audit entry (actor: none, i.e. the system). A fresh
install has no rule versions when this runs; its seeds (hajiri/payroll/seeds.py) ship the same values, approved, as every
shipped rule version is. The values are copied here on purpose, so that later edits of the seeds do not change what this
migration did.

Reversible: going back deletes the proposals that are still pending.
"""
from datetime import date

from django.db import migrations
from django.db.models import Q

PROPOSED = 'Proposed by the upgrade (migration 0015), pending a platform administrator\'s approval. '
NEW_RULES = [
    {'key': 'tax.sst_exemptions', 'from': date(2025, 7, 17), 'fromBs': '2082-04-01',
     'value': {'regimes': ['ssf'], 'retirementContributors': False},
     'source': 'https://ird.gov.np/content/13405/income-tax-act--2058--as-amended-by/',
     'note': ('Income Tax Act 2058, Schedule 1 s.1(1)(a) proviso (unchanged by Finance Act 2083): the 1% is not charged on '
              'contributors to the contribution-based SSF or the Pension Fund, pension income and registered sole proprietors; '
              'only the SSF has a regime in Hajiri. EPF (pf regime) and CIT contributors pay the 1%. A chartered accountant '
              'should confirm IRD practice. Until this is approved payroll uses the earlier reading: SSF, the pf regime and any '
              'retirement contributor.'),
     'why': 'SST waiver limited to the contribution-based SSF'},
    {'key': 'labour.final_settlement_days', 'from': date(2017, 9, 4), 'fromBs': '2074-05-19', 'value': {'days': 15},
     'source': 'https://faolex.fao.org/docs/pdf/NEP225978.pdf',
     'note': ('Labour Act 2074 Sec 148: all dues within 15 days of the termination. Payroll shows the due date of a final '
              'settlement and warns when it is late; it does not block.'),
     'why': 'Final dues within 15 days'},
    {'key': 'labour.deduction_caps', 'from': date(2025, 7, 17), 'fromBs': '2082-04-01',
     'value': {'recoveryRate': '0.33', 'recoveryCodes': ['LOAN', 'ADVANCE'], 'orderedRate': '0.50', 'orderedCodes': [],
               'afterCodes': ['CIT']},
     'source': 'https://lawcommission.gov.np/content/12995/12995-labor-regulation-2075/',
     'note': ('Labour Rules 2075 Rule 19: recovery for employer-provided services and losses at most 33% of monthly pay, court- '
              'or authority-ordered amounts at most 50%, worked out after trade-union, collective-agreement and CIT amounts. '
              'Payroll flags a payslip over a cap; it does not cut the deduction. Which components count as recoveries (here '
              'loan and advance recovery) and as ordered amounts (none by default) is a reading for a labour lawyer to confirm.'),
     'why': 'Deduction caps of 33% and 50%'},
]
FY_2083 = date(2026, 7, 17)
DEDUCTIONS = {
    'source': 'https://lawcommission.gov.np/content/13588/economic-ann--2083/',
    'note': ('Finance Act 2083 amending Income Tax Act 2058 s.12(2), also in the IRD information booklet: donation cap '
             'Rs 3,00,000 from FY 2083/84 (was Rs 1,00,000); every other value as in the version it supersedes. Commencement '
             '(Shrawan 1, 2083 or the Act\'s own date) to be confirmed by a tax professional.'),
}


def _audit(AuditLog, r, why: str) -> None:
    AuditLog.objects.create(actor_id=None, action='create', table_name='rule_version', row_id=str(r.pk), before=None,
                            after={'source': 'migration 0015', 'ruleKey': r.rule_key, 'validFromAd': r.valid_from_ad.isoformat(),
                                   'status': 'pending', 'why': why},
                            prev_hash='', row_hash='')


def forward(apps, schema_editor):
    RuleVersion = apps.get_model('hajiri', 'RuleVersion')
    AuditLog = apps.get_model('hajiri', 'AuditLog')
    versions = RuleVersion.objects.filter(jurisdiction='NP')
    if not versions.exists():
        return  # a fresh install: the seeds ship these values approved
    for n in NEW_RULES:
        if not versions.filter(rule_key=n['key']).exists():
            r = RuleVersion.objects.create(rule_key=n['key'], jurisdiction='NP', valid_from_ad=n['from'], valid_from_bs=n['fromBs'],
                                           value=n['value'], source_url=n['source'], note=PROPOSED + n['note'])
            _audit(AuditLog, r, n['why'])
    base = (versions.filter(rule_key='tax.deductions', approved_at__isnull=False, valid_from_ad__lt=FY_2083)
            .filter(Q(valid_to_ad__isnull=True) | Q(valid_to_ad__gte=FY_2083))
            .order_by('-valid_from_ad', '-created_at').first())
    if (base and isinstance(base.value, dict) and str(base.value.get('donationCap')) != '300000'
            and not versions.filter(rule_key='tax.deductions', valid_from_ad=FY_2083).exists()):
        r = RuleVersion.objects.create(rule_key='tax.deductions', jurisdiction='NP', valid_from_ad=FY_2083, valid_from_bs='2083-04-01',
                                       value={**base.value, 'donationCap': '300000'}, source_url=DEDUCTIONS['source'],
                                       note=PROPOSED + DEDUCTIONS['note'], supersedes_id=base.pk)
        _audit(AuditLog, r, 'Finance Act 2083 donation cap')


def backward(apps, schema_editor):
    RuleVersion = apps.get_model('hajiri', 'RuleVersion')
    proposed = Q(rule_key='tax.deductions', valid_from_ad=FY_2083)
    for n in NEW_RULES:
        proposed |= Q(rule_key=n['key'], valid_from_ad=n['from'])
    (RuleVersion.objects.filter(approved_at__isnull=True, created_by__isnull=True, note__startswith=PROPOSED)
     .filter(proposed).delete())


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0014_salary_assignment_history'),
    ]

    operations = [
        migrations.RunPython(forward, backward),
    ]
