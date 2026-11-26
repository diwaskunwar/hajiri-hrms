"""
Statutory rule versions need a platform-level approval before payroll uses them.

Schema: rule_version.created_by (who added the version; the approver must be someone else), approval_source (how it
was approved) and approval_note.

Data, so that switching payroll to approved-only versions does not change anyone's pay:
- created_by is filled in from the audit log ('create' entries for the row) where the account still exists.
- Versions that were already approved keep their approval and are marked 'legacy' (approved by a company's HR user
  before platform approval existed).
- Versions that were not approved but are in force on the day this migration runs (valid_from_ad on or before the
  Nepal date) are approved by the migration ('migration'), because every company's payroll already uses them. The
  note says whether a payroll run used the version. Each one gets an audit entry (actor: none, i.e. the system).
- Versions that start after that day stay pending: they are listed by `manage.py statutory_rules inventory` and by the
  pay-run preflight, and a platform administrator approves them (or not) before they take effect.

Idempotent: every UPDATE skips rows already handled. Reversible: going back clears the migration's approvals (with an
audit entry each) and drops the columns.
"""
import django.db.models.deletion
from django.db import migrations, models

TODAY = "(now() AT TIME ZONE 'Asia/Kathmandu')::date"

FORWARD = [
    # Who created each version, from the hash-chained audit log (first 'create' entry per row).
    """
    UPDATE public.rule_version r SET created_by = a.actor_id
      FROM (SELECT DISTINCT ON (row_id) row_id, actor_id FROM public.audit_log
             WHERE table_name = 'rule_version' AND action = 'create' AND actor_id IS NOT NULL
             ORDER BY row_id, id) a
     WHERE r.id::text = a.row_id AND r.created_by IS NULL
       AND EXISTS (SELECT 1 FROM public.app_user u WHERE u.id = a.actor_id)
    """,
    # Approved before this change (by any company's HR user): kept, and marked as such.
    """
    UPDATE public.rule_version SET approval_source = 'legacy',
           approval_note = 'Approved by a company HR user before platform-level approval existed (migration 0007). '
                           || 'Review it with manage.py statutory_rules inventory.'
     WHERE approved_at IS NOT NULL AND approval_source IS NULL
    """,
    # In force but never approved: payroll already uses it, so the migration approves it (no change in pay) and says
    # whether a run used it. The audit entries are written first, from the same selection.
    f"""
    INSERT INTO public.audit_log (actor_id, action, table_name, row_id, before, after, prev_hash, row_hash)
    SELECT NULL, 'approve', 'rule_version', r.id::text, NULL,
           jsonb_build_object('source', 'migration', 'ruleKey', r.rule_key, 'validFromAd', r.valid_from_ad,
                              'usedByRuns', (SELECT count(DISTINCT s.run_id) FROM public.payslip s WHERE r.id = ANY (s.rule_version_ids))),
           '', ''
      FROM public.rule_version r
     WHERE r.approved_at IS NULL AND r.approval_source IS NULL AND r.valid_from_ad <= {TODAY}
     ORDER BY r.rule_key, r.valid_from_ad, r.id
    """,
    f"""
    UPDATE public.rule_version r SET approved_at = now(), approval_source = 'migration',
           approval_note = 'In force when platform approval became mandatory (migration 0007); approved by the system so '
                           || 'pay does not change. '
                           || CASE WHEN EXISTS (SELECT 1 FROM public.payslip s WHERE r.id = ANY (s.rule_version_ids))
                                   THEN 'Used by ' || (SELECT count(DISTINCT s.run_id) FROM public.payslip s WHERE r.id = ANY (s.rule_version_ids))
                                        || ' payroll run(s). '
                                   ELSE 'Not used by any payroll run yet. ' END
                           || 'Review it with manage.py statutory_rules inventory.'
     WHERE r.approved_at IS NULL AND r.approval_source IS NULL AND r.valid_from_ad <= {TODAY}
    """,
]

BACKWARD = [
    """
    INSERT INTO public.audit_log (actor_id, action, table_name, row_id, before, after, prev_hash, row_hash)
    SELECT NULL, 'revoke_approval', 'rule_version', id::text, jsonb_build_object('source', 'migration'), NULL, '', ''
      FROM public.rule_version WHERE approval_source = 'migration' ORDER BY rule_key, valid_from_ad, id
    """,
    "UPDATE public.rule_version SET approved_at = NULL WHERE approval_source = 'migration' AND approved_by IS NULL",
]


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0008_rate_limit_event'),
    ]

    operations = [
        migrations.AddField(
            model_name='ruleversion',
            name='approval_note',
            field=models.TextField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='ruleversion',
            name='approval_source',
            field=models.TextField(blank=True, choices=[('user', 'Approved in the app by a platform administrator'), ('cli', 'Approved with manage.py statutory_rules'), ('seed', 'Shipped with the release'), ('migration', 'In force when approval became mandatory'), ('legacy', 'Approved by company HR before platform approval existed')], null=True),
        ),
        migrations.AddField(
            model_name='ruleversion',
            name='created_by',
            field=models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='rule_versions_as_created_by', to='hajiri.appuser'),
        ),
        migrations.RunSQL(FORWARD, BACKWARD),
    ]
