"""Statutory rule versions and the standard salary components (port of payroll/seed.ts). Rule versions are
jurisdiction-wide, not per company; idempotent on (rule_key, valid_from_ad)."""
from __future__ import annotations

from django.db import transaction
from django.db.models.functions import Now

from engines.payroll import DEFAULT_COMPONENTS, DEFAULT_RULES, TAX_SCHEDULE_2082, TAX_SCHEDULE_2083

from hajiri.db.models import RuleVersion, SalaryComponent, SalaryStructure, SalaryStructureVersion
from hajiri.people.labour import SHIPPED as LABOUR_HR_RULES
from hajiri.worker.registry import company_seeder

# Statutory corrections and labour rules. Migration 0015 proposes the
# same values, pending approval by a platform administrator, on installs that already have rule versions. Each source is
# the primary text.
FA_2083_DEDUCTIONS = {**DEFAULT_RULES['tax.deductions'], 'donationCap': '300000'}
FA_2083_DEDUCTIONS_SOURCE = 'https://lawcommission.gov.np/content/13588/economic-ann--2083/'
FA_2083_DEDUCTIONS_NOTE = ('Finance Act 2083 amending Income Tax Act 2058 s.12(2), also in the IRD information booklet: donation '
                           'cap Rs 3,00,000 from FY 2083/84 (was Rs 1,00,000); other values as FY 2082/83. Commencement '
                           '(Shrawan 1, 2083 or the Act\'s own date) to be confirmed by a tax professional.')
SST_EXEMPTIONS = {'regimes': ['ssf'], 'retirementContributors': False}
SST_EXEMPTIONS_SOURCE = 'https://ird.gov.np/content/13405/income-tax-act--2058--as-amended-by/'
SST_EXEMPTIONS_NOTE = ('Income Tax Act 2058, Schedule 1 s.1(1)(a) proviso (unchanged by Finance Act 2083): the 1% is not charged '
                       'on contributors to the contribution-based SSF or the Pension Fund, pension income and registered sole '
                       'proprietors; only the SSF has a regime in Hajiri. EPF (pf regime) and CIT contributors pay the 1%. A '
                       'chartered accountant should confirm IRD practice. The reading before this version waived it for the '
                       'pf regime and any retirement contributor: {"regimes": ["ssf", "pf"], "retirementContributors": true}.')

SETTLEMENT_DAYS = {'days': 15}
SETTLEMENT_DAYS_SOURCE = 'https://faolex.fao.org/docs/pdf/NEP225978.pdf'
SETTLEMENT_DAYS_NOTE = ('Labour Act 2074 Sec 148: all dues within 15 days of the termination. Payroll shows the due date of a '
                        'final settlement and warns when it is late; it does not block.')
DEDUCTION_CAPS = {'recoveryRate': '0.33', 'recoveryCodes': ['LOAN', 'ADVANCE'], 'orderedRate': '0.50', 'orderedCodes': [],
                  'afterCodes': ['CIT']}
DEDUCTION_CAPS_SOURCE = 'https://lawcommission.gov.np/content/12995/12995-labor-regulation-2075/'
DEDUCTION_CAPS_NOTE = ('Labour Rules 2075 Rule 19: recovery for employer-provided services and losses at most 33% of monthly pay, '
                       'court- or authority-ordered amounts at most 50%, worked out after trade-union, collective-agreement and '
                       'CIT amounts. Payroll flags a payslip over a cap; it does not cut the deduction. Which components count '
                       'as recoveries (here loan and advance recovery) and as ordered amounts (none by default) is a reading '
                       'for a labour lawyer to confirm. The start date is the first fiscal year Hajiri covers, not the date '
                       'of the Rules.')

WORKING_TIME = {'dailyHours': 8, 'weeklyHours': 48, 'otDayMin': 240, 'otWeekMin': 1440, 'weeklyRestDays': 1}
WORKING_TIME_SOURCE = 'https://faolex.fao.org/docs/pdf/NEP225978.pdf'
WORKING_TIME_NOTE = ('Labour Act 2074 Sec 28 (8 h a day, 48 h a week), Sec 30(1) (overtime at most 4 h a day and 24 h a week) and '
                     'Sec 40 (one day of weekly leave; the English translation says "one day in each month", read as weekly '
                     'as the heading says; the Nepali original was not checked). Used only for roster warnings '
                     '(nothing is blocked). Nepali counsel should confirm the readings.')

RULES = [
    {'key': 'tax.schedule', 'fromAd': '2025-07-17', 'toAd': '2026-07-16', 'fromBs': '2082-04-01', 'toBs': '2083-03-32', 'value': TAX_SCHEDULE_2082,
     'source': 'https://lawalpine.com/blog/salary-tax-calculator-nepal-2082-83', 'note': 'Finance Act 2082: six bands, single and couple'},
    {'key': 'tax.schedule', 'fromAd': '2026-07-17', 'toAd': None, 'fromBs': '2083-04-01', 'toBs': None, 'value': TAX_SCHEDULE_2083,
     'source': 'https://frontline.com.np/blog/nepal-income-tax-slabs-fy-2083-84/', 'note': 'Finance Act 2083: single table; verify against the IRD circular (Gap G-1)'},
    {'key': 'tax.deductions', 'fromAd': '2025-07-17', 'toAd': '2026-07-16', 'fromBs': '2082-04-01', 'toBs': '2083-03-32',
     'value': DEFAULT_RULES['tax.deductions'], 'source': 'https://notarynepal.com/blog/tax-rate-in-nepal'},
    # Finance Act 2083 raised the donation cap of ITA s.12(2) from one lakh to three lakh. From the
    # start of FY 2083/84; whether it applies from Shrawan 1 or immediately needs confirmation.
    {'key': 'tax.deductions', 'fromAd': '2026-07-17', 'toAd': None, 'fromBs': '2083-04-01', 'toBs': None,
     'value': FA_2083_DEDUCTIONS, 'source': FA_2083_DEDUCTIONS_SOURCE, 'note': FA_2083_DEDUCTIONS_NOTE},
    # The 1% social security tax is waived only for contributors to the contribution-based SSF (and to the Pension Fund,
    # for pension income and registered sole proprietors, none of which Hajiri models).
    {'key': 'tax.sst_exemptions', 'fromAd': '2025-07-17', 'toAd': None, 'fromBs': '2082-04-01', 'toBs': None,
     'value': SST_EXEMPTIONS, 'source': SST_EXEMPTIONS_SOURCE, 'note': SST_EXEMPTIONS_NOTE},
    {'key': 'labour.final_settlement_days', 'fromAd': '2017-09-04', 'toAd': None, 'fromBs': '2074-05-19', 'toBs': None,
     'value': SETTLEMENT_DAYS, 'source': SETTLEMENT_DAYS_SOURCE, 'note': SETTLEMENT_DAYS_NOTE},
    {'key': 'labour.deduction_caps', 'fromAd': '2025-07-17', 'toAd': None, 'fromBs': '2082-04-01', 'toBs': None,
     'value': DEDUCTION_CAPS, 'source': DEDUCTION_CAPS_SOURCE, 'note': DEDUCTION_CAPS_NOTE},
    {'key': 'labour.working_time', 'fromAd': '2017-09-04', 'toAd': None, 'fromBs': '2074-05-19', 'toBs': None,
     'value': WORKING_TIME, 'source': WORKING_TIME_SOURCE, 'note': WORKING_TIME_NOTE},
    # The Labour Act rules the HR modules read (hajiri/people/labour.py; migration 0022 proposes them on upgraded installs).
    *LABOUR_HR_RULES,
    {'key': 'ssf.rates', 'fromAd': '2019-07-17', 'toAd': None, 'fromBs': '2076-04-01', 'toBs': None, 'value': DEFAULT_RULES['ssf.rates'],
     'source': 'https://pioneerlaw.com/?p=198'},
    {'key': 'pf.rates', 'fromAd': '2017-09-04', 'toAd': None, 'fromBs': '2074-05-19', 'toBs': None, 'value': DEFAULT_RULES['pf.rates'],
     'source': 'https://faolex.fao.org/docs/pdf/NEP225978.pdf', 'note': 'Labour Act 2074 Sec 52-53'},
    {'key': 'ot.multiplier', 'fromAd': '2017-09-04', 'toAd': None, 'fromBs': '2074-05-19', 'toBs': None, 'value': DEFAULT_RULES['ot.multiplier'],
     'source': 'https://faolex.fao.org/docs/pdf/NEP225978.pdf', 'note': 'Sec 31(1); weekly-off/holiday work may instead earn substitute leave (Sec 42)'},
    {'key': 'festival.allowance', 'fromAd': '2017-09-04', 'toAd': None, 'fromBs': '2074-05-19', 'toBs': None, 'value': DEFAULT_RULES['festival.allowance'],
     'source': 'https://faolex.fao.org/docs/pdf/NEP225978.pdf', 'note': 'Sec 37'},
    {'key': 'min_wage', 'fromAd': '2023-08-17', 'toAd': '2025-07-16', 'fromBs': '2080-05-01', 'toBs': '2082-03-32',
     'value': {'basic': '10820', 'dearness': '6480', 'total': '17300', 'daily': '667', 'hourly': '89', 'partTimeHourly': '95'},
     'source': 'https://pradhanlaw.com/publications/minimum-remuneration-notice-2082-2025-ad', 'note': 'superseded Notice 2080'},
    {'key': 'min_wage', 'fromAd': '2025-07-17', 'toAd': None, 'fromBs': '2082-04-01', 'toBs': None, 'value': DEFAULT_RULES['min_wage'],
     'source': 'https://thehimalayantimes.com/nepal/govt-hikes-workers-minimum-wage-to-rs-19550-per-month', 'note': 'Notice 2082'},
    {'key': 'bonus.caps', 'fromAd': '2017-09-04', 'toAd': None, 'fromBs': '2074-05-19', 'toBs': None,
     'value': {'poolRate': '0.10', 'monthsCapLow': 8, 'monthsCapHigh': 6, 'lowPayThreshold': '39100', 'minWorkedFraction': '0.5', 'payWithinMonths': 8},
     'source': 'https://nepallaws.com/Laws/bonus-act-2030/section-7-amount-to-be-obtained-for-bonus-and-its-assessment/'},
    {'key': 'ssf.deposit_days', 'fromAd': '2019-07-17', 'toAd': '2025-07-29', 'fromBs': '2076-04-01', 'toBs': '2082-04-13', 'value': {'days': 15},
     'source': 'https://pioneerlaw.com/?p=1337'},
    {'key': 'ssf.deposit_days', 'fromAd': '2025-07-30', 'toAd': None, 'fromBs': '2082-04-14', 'toBs': None, 'value': {'days': 25, 'lateInterest': '0.10'},
     'source': 'https://nepallaws.com/Laws/the-contribution-based-social-security-act-2074/chapter-2-provision-related-to-contribution-based-social-security-scheme/section-4-contribution-to-be-deposited/'},
    {'key': 'tds.deposit_days', 'fromAd': '2017-09-04', 'toAd': None, 'fromBs': '2074-05-19', 'toBs': None,
     'value': {'days': 25, 'lateInterest': '0.15', 'annualReturnBy': 'Ashwin end'}, 'source': 'https://lawalpine.com/blog/tds-in-nepal'},
    {'key': 'payroll.proration', 'fromAd': '2017-09-04', 'toAd': None, 'fromBs': '2074-05-19', 'toBs': None,
     'value': {'default': 'bs_calendar_days', 'alternatives': ['fixed_30', '26_day'], 'hourlyDivisor': 208}, 'source': 'Common payroll practice in Nepal (not set by law)'},
]


# Earnings a one-time input may make negative (a correction that recovers an overpayment);
REVERSIBLE = frozenset({'ARREARS'})


def seed_payroll_defaults(company_id: str) -> dict[str, int]:
    """The shipped rule versions are part of the release (reviewed with the code), so they are stored approved, source
    'seed'. A version that already exists for the same rule and start date is left as it is (approved or not)."""
    rules = 0
    for r in RULES:
        _, created = RuleVersion.objects.get_or_create(
            rule_key=r['key'], jurisdiction='NP', valid_from_ad=r['fromAd'],
            defaults={'valid_to_ad': r['toAd'], 'valid_from_bs': r['fromBs'], 'valid_to_bs': r['toBs'], 'value': r['value'],
                      'source_url': r['source'], 'note': r.get('note'), 'approved_at': Now(),
                      'approval_source': RuleVersion.ApprovalSource.SEED, 'approval_note': 'Shipped with the release'})
        rules += created
    have = set(SalaryComponent.objects.for_company(company_id).values_list('code', flat=True))
    missing = [SalaryComponent(company_id=company_id, code=c['code'], name_en=c['nameEn'], name_ne=c.get('nameNe'), type=c['type'],
                               formula=c.get('formula'), condition=c.get('condition'), depends_on_payment_days=c['dependsOnPaymentDays'],
                               taxable=c['taxable'], statutory=bool(c.get('statutory', False)), rounding=c['rounding'],
                               sort_order=c['sortOrder'], allow_negative=c['code'] in REVERSIBLE)
               for c in DEFAULT_COMPONENTS if c['code'] not in have]
    SalaryComponent.objects.bulk_create(missing, ignore_conflicts=True)
    structures = 0
    with transaction.atomic():
        s, created = SalaryStructure.objects.get_or_create(company_id=company_id, code='STD', defaults={'name_en': 'Standard structure'})
        if created:
            SalaryStructureVersion.objects.create(structure=s, version=1, components=[{'code': c['code']} for c in DEFAULT_COMPONENTS])
            structures = 1
    return {'rules': rules, 'components': len(missing), 'structures': structures}


@company_seeder('payroll', order=10)
def _seed(company_id):
    return seed_payroll_defaults(company_id)
