"""
The Labour Act Sec 41 minimum of paid public holidays proposed for review, in the scheme of the HR modules' Labour Act
rules (migration labour_rules_proposed; hajiri/people/labour.py):
on an install that already has rule versions, this adds `labour.public_holiday_min` PENDING. A migration never
approves it: a platform administrator reviews and approves it in Payroll setup > Tax & SSF rules (or
`manage.py statutory_rules approve`). Until then the Sec 41 check of holiday calendars (shifts/sec41.py) is not run and
says why.

Value: 13 paid public holidays a year including May Day; women 14 including International Women's Day (Labour Act 2074
Sec 41(1), Law Commission English translation source P9; the Nepali text prevails). From 2017-09-04
(2074-05-19, the Act's commencement, as the other Labour Act versions), open-ended.

A fresh install has no rule versions when this runs; its seeds (hajiri/payroll/seeds.py, from hajiri/people/labour.py
SHIPPED) ship the same value approved. The value is copied here on purpose, so that later edits of the seeds do not
change what this migration did.

The proposal gets an audit entry (actor: none, i.e. the system) through the audit helper, as every row after the
audit-chain cut-over must (hj_audit_append, keyed MAC); never through the historical AuditLog model.

Nothing is computed from it except the warning of the Sec 41 check; no attendance, leave or payroll figure changes.
Reversible: going back deletes the proposal while it is still pending.
"""
from datetime import date

from django.db import migrations

KEY = 'labour.public_holiday_min'
PROPOSED = ('Proposed by the upgrade (migration labour_public_holiday_min), pending a '
            "platform administrator's approval. ")
SOURCE = 'https://faolex.fao.org/docs/pdf/NEP225978.pdf'
START, START_BS = date(2017, 9, 4), '2074-05-19'
VALUE = {'total': 13, 'female': 14, 'required': ['may_day'], 'requiredFemale': ['womens_day']}
NOTE = ("Labour Act 2074 Sec 41(1): 13 paid public holidays a year including May Day; women 14 including International "
        "Women's Day. Sec 41(2): the days are set by the sector regulator, or else by the employer. Read only by the Sec "
        '41 check of holiday calendars, which warns HR and never blocks. Whether a holiday on a weekly day off counts, '
        'and how the minimum applies to part of a year, are for a labour lawyer to confirm.')


def forward(apps, schema_editor):
    RuleVersion = apps.get_model('hajiri', 'RuleVersion')
    using = schema_editor.connection.alias
    versions = RuleVersion.objects.using(using).filter(jurisdiction='NP')
    if not versions.exists():
        return  # a fresh install: the seeds ship this value approved
    if versions.filter(rule_key=KEY).exists():
        return
    r = RuleVersion.objects.using(using).create(rule_key=KEY, jurisdiction='NP', valid_from_ad=START, valid_from_bs=START_BS,
                                                value=VALUE, source_url=SOURCE, note=PROPOSED + NOTE)
    # The audit helper, not the historical AuditLog model: after the cut-over every row goes through hj_audit_append.
    from hajiri.core.audit import audit
    audit('create', 'rule_version', actor_id=None, row_id=str(r.pk), using=using,
          after={'source': 'migration labour_public_holiday_min', 'ruleKey': KEY, 'validFromAd': START.isoformat(),
                 'status': 'pending', 'why': 'Minimum paid public holidays for the Sec 41 check (Labour Act Sec 41)'})


def backward(apps, schema_editor):
    RuleVersion = apps.get_model('hajiri', 'RuleVersion')
    (RuleVersion.objects.using(schema_editor.connection.alias)
     .filter(rule_key=KEY, jurisdiction='NP', valid_from_ad=START, approved_at__isnull=True, created_by__isnull=True,
             note__startswith=PROPOSED).delete())


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0031_holiday_calendar_and_scope'),
    ]

    operations = [
        migrations.RunPython(forward, backward),
    ]
