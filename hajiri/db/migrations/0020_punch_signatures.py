"""
Punches name the key that signed them.

- punch_signing_key: each public key the gateway signs with, recorded by the gateway the first time it stores a punch.
  Append-only (no UPDATE, DELETE or TRUNCATE), watched by the DDL alerts.
- punch_event.signing_key_id and punch_quarantine.signing_key_id: the key of each new punch. Punches stored before
  this migration keep NULL and are reported as legacy (their public key was never recorded); nothing is rewritten.
- The quarantine guard (0007) also refuses changes to signing_key_id.
- Pay runs approved before approvals were signed and not yet locked: a 'legacy_approvals' checkpoint records their
  unkeyed signature and totals, so locking them keeps working even where no audit record of the approval exists
  (hajiri.core.signing.payroll_approval); any later change to them does not verify.
"""
from django.db import migrations, models
from django.db.models.functions import Now

WATCHED_0013 = (r'public\.(audit_log|audit_chain_checkpoint|security_alert|punch_event|forbid_mutation|hj_audit_|'
                r'hj_accept_audit_row|hj_forbid_truncate|hj_record_|hj_security_alert|hj_ensure_punch_partition|'
                r'hj_watched)')
WATCHED = WATCHED_0013[:-1] + r'|punch_signing_key|hj_punch_quarantine_guard)'


def guard(columns: str) -> str:
    new = ', '.join(f'NEW.{c}' for c in columns.split())
    old = ', '.join(f'OLD.{c}' for c in columns.split())
    return r"""
CREATE OR REPLACE FUNCTION public.hj_punch_quarantine_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'punch_quarantine is append-only; DELETE is not allowed';
  END IF;
  IF (""" + new + r""")
     IS DISTINCT FROM
     (""" + old + r""") THEN
    RAISE EXCEPTION 'a quarantined punch cannot be changed';
  END IF;
  IF OLD.status <> 'pending' THEN
    RAISE EXCEPTION 'a decided quarantined punch is final';
  END IF;
  RETURN NEW;
END $$;
"""


GUARDED = ('id company_id device_id device_sn vendor device_user_pin employee_id punched_at device_local_time local_date '
           'direction verify_mode source raw gateway_signature idempotency_key reason detail received_at')


def watched(regex: str) -> str:
    return ("CREATE OR REPLACE FUNCTION public.hj_watched(identity text) RETURNS boolean LANGUAGE sql IMMUTABLE\n"
            f"    AS $$ SELECT identity ~ '{regex}' $$;\n")


FORWARD = r"""
CREATE TRIGGER punch_signing_key_immutable BEFORE DELETE OR UPDATE ON public.punch_signing_key
    FOR EACH ROW EXECUTE FUNCTION public.forbid_mutation();
CREATE TRIGGER hj_no_truncate BEFORE TRUNCATE ON public.punch_signing_key
    FOR EACH STATEMENT EXECUTE FUNCTION public.hj_forbid_truncate();
""" + watched(WATCHED) + guard(GUARDED.replace('gateway_signature', 'gateway_signature signing_key_id'))

BACKWARD = r"""
DROP TRIGGER hj_no_truncate ON public.punch_signing_key;
DROP TRIGGER punch_signing_key_immutable ON public.punch_signing_key;
""" + watched(WATCHED_0013) + guard(GUARDED)


LEGACY_APPROVALS = r"""
INSERT INTO public.audit_chain_checkpoint (kind, audit_id, row_hash, detail)
SELECT 'legacy_approvals', coalesce((SELECT max(id) FROM public.audit_log), 0), NULL,
       jsonb_build_object('runs', coalesce(jsonb_object_agg(r.id::text, jsonb_build_object(
           'signature', r.approval_signature, 'totals', r.totals)), '{}'::jsonb))
FROM public.payroll_run r
WHERE r.status = 'approved' AND r.locked_at IS NULL AND r.approval_signature LIKE 'sha256:%';
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0019_audit_integrity'),
    ]

    operations = [
        migrations.CreateModel(
            name='PunchSigningKey',
            fields=[
                ('key_id', models.TextField(primary_key=True, serialize=False)),
                ('public_key', models.TextField()),
                ('first_seen_at', models.DateTimeField(db_default=Now())),
            ],
            options={
                'db_table': 'punch_signing_key',
            },
        ),
        migrations.AddField(
            model_name='punchevent',
            name='signing_key_id',
            field=models.TextField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='punchquarantine',
            name='signing_key_id',
            field=models.TextField(blank=True, null=True),
        ),
        migrations.RunSQL(FORWARD, BACKWARD),
        migrations.AlterField(
            model_name='auditchaincheckpoint',
            name='kind',
            field=models.TextField(choices=[('cutover', 'Cutover'), ('fork', 'Fork'), ('accepted', 'Accepted'),
                                            ('legacy_approvals', 'Legacy Approvals')]),
        ),
        # Checkpoints are append-only: a rollback leaves the snapshot, which earlier code ignores.
        migrations.RunSQL(LEGACY_APPROVALS, migrations.RunSQL.noop),
    ]
