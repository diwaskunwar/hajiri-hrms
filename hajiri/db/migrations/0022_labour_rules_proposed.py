"""
Labour Act rules of the HR modules proposed for review, in
the scheme of migration 0015: on an install that already has rule versions, this adds the versions below, all PENDING. A
migration never approves them: a platform administrator reviews and approves each in Payroll setup > Tax & SSF rules (or
`manage.py statutory_rules approve`). Until a rule is approved Hajiri does not apply it and keeps the behaviour before
this release (hajiri/people/labour.py).

- labour.notice_days (Sec 144): notice by length of service, recorded on resignations and terminations; never blocks.
- labour.probation_months (Sec 13): a probation end more than six months after joining is refused.
- labour.show_cause_days (Sec 135): seven days to explain before any punishment.
- labour.discipline_months (Sec 137): the decision deadline shown on a disciplinary case.
- labour.resignation_accept_days (Sec 141): fifteen days to accept a resignation; after them it counts as accepted, and
  the daily job accepts the ones still waiting (pending resignations older than fifteen days are accepted the first night
  after approval, or flagged to HR when their last working day has passed).
- labour.retirement_age (Sec 147): 58, flagged for confirmation (a 2025 ordinance reportedly said 60).

Each proposal gets an audit entry (actor: none, i.e. the system), written through the audit helper and so through
hj_audit_append with its keyed MAC: this migration runs after the audit-chain cut-over (0019_audit_integrity), where a row
written any other way is reported by the nightly verifier as unsigned. A fresh install
has no rule versions when this runs; its seeds (hajiri/payroll/seeds.py, from hajiri/people/labour.py SHIPPED) ship the
same values approved. The values are copied here on purpose, so that later edits of the seeds do not change what this
migration did.

Reversible: going back deletes the proposals that are still pending.
"""
from datetime import date

from django.db import migrations
from django.db.models import Q

PROPOSED = 'Proposed by the upgrade (migration 0022), pending a platform administrator\'s approval. '
SOURCE = 'https://faolex.fao.org/docs/pdf/NEP225978.pdf'
START, START_BS = date(2017, 9, 4), '2074-05-19'
NEW_RULES = [
    {'key': 'labour.notice_days',
     'value': {'tiers': [{'upTo': {'weeks': 4}, 'days': 1}, {'upTo': {'years': 1}, 'days': 7}, {'days': 30}]},
     'note': ('Labour Act 2074 Sec 144(1): at least 1 day of notice for up to four weeks of service, 7 days for four weeks to '
              'one year, 30 days for more than one year, except when employment ends by action for misconduct. Recorded on '
              'resignations, probation terminations and terminations HR records, with any shortfall shown; never blocks. '
              'Until approved, a resignation records the company\'s own notice figure as before.'),
     'why': 'Notice by length of service (Labour Act Sec 144)'},
    {'key': 'labour.probation_months', 'value': {'months': 6},
     'note': ('Labour Act 2074 Sec 13: probation for six months, read as a ceiling (AD or BS reading). A probation end set or '
              'changed later than that is refused; ends recorded before approval are kept.'),
     'why': 'Probation ceiling of six months (Labour Act Sec 13)'},
    {'key': 'labour.show_cause_days', 'value': {'days': 7},
     'note': ('Labour Act 2074 Sec 135: a show-cause notice gives seven days to explain before any punishment. A shorter '
              'deadline is refused; an action with no notice in Hajiri, or before the deadline, needs HR\'s confirmation.'),
     'why': 'Minimum show-cause window (Labour Act Sec 135)'},
    {'key': 'labour.discipline_months', 'value': {'startWithin': 2, 'decideWithin': 3},
     'note': 'Labour Act 2074 Sec 137: action within two months of learning of the misconduct, decided within three months.',
     'why': 'Disciplinary decision deadline (Labour Act Sec 137)'},
    {'key': 'labour.resignation_accept_days', 'value': {'days': 15},
     'note': ('Labour Act 2074 Sec 141: accepted within fifteen days or deemed accepted from the next day. Once approved, the '
              'daily job accepts resignations left unanswered longer, including ones already waiting, with the proposed last '
              'working day; when that day has passed, HR is asked instead (141(5)).'),
     'why': 'Resignation accepted by law after fifteen days (Labour Act Sec 141)'},
    {'key': 'labour.retirement_age', 'value': {'age': 58},
     'note': ('Labour Act 2074 Sec 147: retirement at 58. A 2025 ordinance was reported to raise it to 60 but was not found in '
              'the Law Commission text or a Nepal Gazette copy: confirm the age in force with a labour lawyer before approving, '
              'or add a version with the confirmed age.'),
     'why': 'Retirement age from the Act, flagged for confirmation (Labour Act Sec 147)'},
]


def _audit(using: str, r, why: str) -> None:
    # The audit helper, not the historical AuditLog model: after the cut-over every row goes through hj_audit_append.
    from hajiri.core.audit import audit
    audit('create', 'rule_version', actor_id=None, row_id=str(r.pk), using=using,
          after={'source': 'migration 0022', 'ruleKey': r.rule_key, 'validFromAd': r.valid_from_ad.isoformat(),
                 'status': 'pending', 'why': why})


def forward(apps, schema_editor):
    RuleVersion = apps.get_model('hajiri', 'RuleVersion')
    using = schema_editor.connection.alias
    versions = RuleVersion.objects.using(using).filter(jurisdiction='NP')
    if not versions.exists():
        return  # a fresh install: the seeds ship these values approved
    for n in NEW_RULES:
        if not versions.filter(rule_key=n['key']).exists():
            r = RuleVersion.objects.using(using).create(rule_key=n['key'], jurisdiction='NP', valid_from_ad=START,
                                                        valid_from_bs=START_BS, value=n['value'], source_url=SOURCE,
                                                        note=PROPOSED + n['note'])
            _audit(using, r, n['why'])


def backward(apps, schema_editor):
    RuleVersion = apps.get_model('hajiri', 'RuleVersion')
    (RuleVersion.objects.using(schema_editor.connection.alias)
     .filter(approved_at__isnull=True, created_by__isnull=True, note__startswith=PROPOSED, valid_from_ad=START)
     .filter(Q(rule_key__in=[n['key'] for n in NEW_RULES])).delete())


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0021_kiosk_ticket_use'),
    ]

    operations = [
        migrations.RunPython(forward, backward),
    ]
