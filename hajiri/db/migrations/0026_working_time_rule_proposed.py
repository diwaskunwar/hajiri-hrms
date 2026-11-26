"""
Industrial baseline, working-time warnings: the statutory limits the
roster warnings use, as the rule version labour.working_time. On an install that already has rule versions this adds
it PENDING; a migration never approves a rule version. Until a platform administrator approves it (Payroll setup >
Tax & SSF rules, or `manage.py statutory_rules approve`), the working-time report runs only the company-policy checks
and says the statutory ones wait for approval. Nothing is blocked either way: these are warnings.

A fresh install has no rule versions when this runs; its seeds (hajiri/payroll/seeds.py) ship the same value approved.
The value is copied here on purpose, so that later edits of the seeds do not change what this migration did.

Reversible: going back deletes the proposal while it is still pending.
"""
from datetime import date

from django.db import migrations

PROPOSED = 'Proposed by the upgrade (migration 0026), pending a platform administrator\'s approval. '
KEY = 'labour.working_time'
FROM = date(2017, 9, 4)
VALUE = {'dailyHours': 8, 'weeklyHours': 48, 'otDayMin': 240, 'otWeekMin': 1440, 'weeklyRestDays': 1}
SOURCE = 'https://faolex.fao.org/docs/pdf/NEP225978.pdf'
NOTE = ('Labour Act 2074 Sec 28 (8 h a day, 48 h a week), Sec 30(1) (overtime at most 4 h a day and 24 h a week) and Sec 40 '
        '(one day of weekly leave; the English translation says "one day in each month", read as weekly as the heading '
        'says; the Nepali original was not checked). Used only for roster warnings; nothing is blocked. Nepali counsel '
        'should confirm the readings.')


def forward(apps, schema_editor):
    # The audit row goes through the audit helper (hj_audit_append, with the keyed MAC),
    # never a direct insert, which the chain verifier would report as unsigned.
    from hajiri.core.audit import audit
    RuleVersion = apps.get_model('hajiri', 'RuleVersion')
    versions = RuleVersion.objects.filter(jurisdiction='NP')
    if not versions.exists() or versions.filter(rule_key=KEY).exists():
        return  # a fresh install (the seeds ship it approved), or already there
    r = RuleVersion.objects.create(rule_key=KEY, jurisdiction='NP', valid_from_ad=FROM, valid_from_bs='2074-05-19', value=VALUE,
                                   source_url=SOURCE, note=PROPOSED + NOTE)
    audit('create', 'rule_version', actor_id=None, row_id=str(r.pk),
          after={'source': 'migration 0026', 'ruleKey': KEY, 'validFromAd': FROM.isoformat(), 'status': 'pending',
                 'why': 'Working-time limits for roster warnings'},
          using=schema_editor.connection.alias)


def backward(apps, schema_editor):
    RuleVersion = apps.get_model('hajiri', 'RuleVersion')
    RuleVersion.objects.filter(rule_key=KEY, valid_from_ad=FROM, approved_at__isnull=True, created_by__isnull=True,
                               note__startswith=PROPOSED).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0025_rotation_patterns'),
    ]

    operations = [
        migrations.RunPython(forward, backward),
    ]
