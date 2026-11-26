"""
Device gateway security:

* device: source binding, the latest refused source, and an expiry for pending registrations.
* device_command.delivery_nonce: the id sent with each delivery, which an acknowledgement must echo.
* device_command_allowed: the command column becomes an allow-list. Added NOT VALID so old, finished
  commands stay as they are; queued or sent commands outside the list could never be delivered, so they are failed first.
* device_command_request: CLEAR LOG waits for a second person's approval; the database refuses an approval
  by the requester.
* punch_quarantine: device punches held back from attendance until HR accepts them. Append-only: rows are
  never deleted, the punch never changes and a decision is final.

Data changes on existing installs (all reported in the migrate output and the audit log):
* an active terminal with the published demo serial DEMO-01 is disabled; its company, employees and
  punches are kept;
* pending terminals that registered themselves (no company) may still be claimed for 7 days, then expire.
"""
from django.db import migrations, models
import django.db.models.deletion
import django.db.models.functions.datetime

# The commands Hajiri itself ever queues. Mirrored by hajiri.gateway.store.COMMAND_ALLOW_LIST (a test keeps the two
# identical): the web API's COMMANDS, PIN sync, the reconcile query and CLEAR DATA (disposal, which the gateway only
# delivers with GATEWAY_ALLOW_DANGEROUS_COMMANDS=true).
ALLOWED = (r'^(CHECK|INFO|REBOOT|LOG|CLEAR LOG|CLEAR DATA|DATA QUERY USERINFO'
           r'|DATA UPDATE USERINFO PIN=[A-Za-z0-9]{1,24}\tName=[^\t\r\n]{0,24}(\tPri=0)?'
           r'|DATA QUERY ATTLOG StartTime=[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}'
           r'\tEndTime=[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2})$')

FORWARD = f"""
ALTER TABLE public.device
    ADD COLUMN source_cidr text,
    ADD COLUMN source_learned_at timestamp with time zone,
    ADD COLUMN source_confirmed_at timestamp with time zone,
    ADD COLUMN source_confirmed_by uuid CONSTRAINT device_source_confirmed_by_fkey REFERENCES public.app_user(id),
    ADD COLUMN last_source_ip text,
    ADD COLUMN source_refused_ip text,
    ADD COLUMN source_refused_at timestamp with time zone,
    ADD COLUMN pending_expires_at timestamp with time zone,
    ADD CONSTRAINT device_source_cidr_check CHECK ((source_cidr IS NULL) OR ((source_cidr)::cidr IS NOT NULL));

ALTER TABLE public.device_command ADD COLUMN delivery_nonce bigint;
UPDATE public.device_command SET status = 'failed'
 WHERE status = ANY (ARRAY['queued'::text, 'sent'::text]) AND command !~ '{ALLOWED}';
ALTER TABLE public.device_command ADD CONSTRAINT device_command_allowed CHECK ((command ~ '{ALLOWED}'::text)) NOT VALID;

CREATE TABLE public.device_command_request (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    device_id uuid NOT NULL,
    command text NOT NULL,
    reason text NOT NULL,
    requested_by uuid NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    decided_by uuid,
    decided_at timestamp with time zone,
    decision_reason text,
    command_id bigint,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT device_command_request_pkey PRIMARY KEY (id),
    CONSTRAINT device_command_request_command_check CHECK ((command = 'CLEAR LOG'::text)),
    CONSTRAINT device_command_request_reason_check CHECK (((length(btrim(reason)) >= 10) AND (length(reason) <= 500))),
    CONSTRAINT device_command_request_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'approved'::text, 'rejected'::text, 'cancelled'::text]))),
    CONSTRAINT device_command_request_second_person CHECK (((status <> 'approved'::text) OR ((decided_by IS NOT NULL) AND (decided_by <> requested_by)))),
    CONSTRAINT device_command_request_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT device_command_request_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.device(id),
    CONSTRAINT device_command_request_requested_by_fkey FOREIGN KEY (requested_by) REFERENCES public.app_user(id),
    CONSTRAINT device_command_request_decided_by_fkey FOREIGN KEY (decided_by) REFERENCES public.app_user(id),
    CONSTRAINT device_command_request_command_id_fkey FOREIGN KEY (command_id) REFERENCES public.device_command(id)
);
CREATE INDEX device_command_request_device_idx ON public.device_command_request USING btree (device_id, status);

CREATE TABLE public.punch_quarantine (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid,
    device_id uuid NOT NULL,
    device_sn text NOT NULL,
    vendor text NOT NULL,
    device_user_pin text NOT NULL,
    employee_id uuid,
    punched_at timestamp with time zone NOT NULL,
    device_local_time text NOT NULL,
    local_date date NOT NULL,
    direction text NOT NULL,
    verify_mode text NOT NULL,
    source text NOT NULL,
    raw jsonb,
    gateway_signature text,
    idempotency_key text NOT NULL,
    reason text NOT NULL,
    detail jsonb DEFAULT '{{}}'::jsonb NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    received_at timestamp with time zone DEFAULT now() NOT NULL,
    decided_by uuid,
    decided_at timestamp with time zone,
    decision_note text,
    punch_id uuid,
    CONSTRAINT punch_quarantine_pkey PRIMARY KEY (id),
    -- One row per device, PIN and instant, whatever the verify mode.
    CONSTRAINT punch_quarantine_instant_key UNIQUE (device_id, device_user_pin, punched_at),
    CONSTRAINT punch_quarantine_direction_check CHECK ((direction = ANY (ARRAY['in'::text, 'out'::text, 'unknown'::text]))),
    CONSTRAINT punch_quarantine_reason_check CHECK ((reason = ANY (ARRAY['future'::text, 'stale'::text, 'locked'::text]))),
    CONSTRAINT punch_quarantine_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'accepted'::text, 'rejected'::text]))),
    CONSTRAINT punch_quarantine_decided_check CHECK ((((status = 'pending'::text) AND (decided_at IS NULL)) OR ((status <> 'pending'::text) AND (decided_at IS NOT NULL)))),
    CONSTRAINT punch_quarantine_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT punch_quarantine_device_id_fkey FOREIGN KEY (device_id) REFERENCES public.device(id),
    CONSTRAINT punch_quarantine_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES public.employee(id),
    CONSTRAINT punch_quarantine_decided_by_fkey FOREIGN KEY (decided_by) REFERENCES public.app_user(id)
);
CREATE INDEX punch_quarantine_review_idx ON public.punch_quarantine USING btree (company_id, status, received_at);

CREATE FUNCTION public.hj_punch_quarantine_guard() RETURNS trigger
    LANGUAGE plpgsql
    AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'punch_quarantine is append-only; DELETE is not allowed';
  END IF;
  IF (NEW.id, NEW.company_id, NEW.device_id, NEW.device_sn, NEW.vendor, NEW.device_user_pin, NEW.employee_id, NEW.punched_at,
      NEW.device_local_time, NEW.local_date, NEW.direction, NEW.verify_mode, NEW.source, NEW.raw, NEW.gateway_signature,
      NEW.idempotency_key, NEW.reason, NEW.detail, NEW.received_at)
     IS DISTINCT FROM
     (OLD.id, OLD.company_id, OLD.device_id, OLD.device_sn, OLD.vendor, OLD.device_user_pin, OLD.employee_id, OLD.punched_at,
      OLD.device_local_time, OLD.local_date, OLD.direction, OLD.verify_mode, OLD.source, OLD.raw, OLD.gateway_signature,
      OLD.idempotency_key, OLD.reason, OLD.detail, OLD.received_at) THEN
    RAISE EXCEPTION 'a quarantined punch cannot be changed';
  END IF;
  IF OLD.status <> 'pending' THEN
    RAISE EXCEPTION 'a decided quarantined punch is final';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER punch_quarantine_guard BEFORE DELETE OR UPDATE ON public.punch_quarantine
    FOR EACH ROW EXECUTE FUNCTION public.hj_punch_quarantine_guard();
"""

REVERSE = """
DROP TABLE public.punch_quarantine;
DROP FUNCTION public.hj_punch_quarantine_guard();
DROP TABLE public.device_command_request;
ALTER TABLE public.device_command DROP CONSTRAINT device_command_allowed;
ALTER TABLE public.device_command DROP COLUMN delivery_nonce;
ALTER TABLE public.device
    DROP CONSTRAINT device_source_cidr_check,
    DROP COLUMN source_cidr,
    DROP COLUMN source_learned_at,
    DROP COLUMN source_confirmed_at,
    DROP COLUMN source_confirmed_by,
    DROP COLUMN last_source_ip,
    DROP COLUMN source_refused_ip,
    DROP COLUMN source_refused_at,
    DROP COLUMN pending_expires_at;
"""

#: How long a terminal that registered itself before this upgrade may still be claimed.
LEGACY_PENDING_DAYS = 7


def _audit(cur, action: str, row_id: str, after: dict) -> None:
    """An audit_log row with no actor (the upgrade did it); the audit_log_chain trigger fills in the hashes."""
    import json
    cur.execute("INSERT INTO public.audit_log (action, table_name, row_id, after, prev_hash, row_hash) "
                "VALUES (%s, 'device', %s, %s::jsonb, '', '')", [action, row_id, json.dumps(after)])


def secure_existing_devices(apps, schema_editor):
    """Idempotent: an already-disabled DEMO-01 or an already-dated pending row is left alone."""
    with schema_editor.connection.cursor() as cur:
        cur.execute("UPDATE public.device SET status = 'disabled' WHERE serial_no = 'DEMO-01' AND status = 'active' "
                    "RETURNING id, company_id")
        demo = cur.fetchall()
        for did, cid in demo:
            _audit(cur, 'disable', str(did), {'serialNo': 'DEMO-01', 'companyId': str(cid) if cid else None,
                                              'reason': 'The demo terminal serial is public; disabled by the upgrade'})
        cur.execute("UPDATE public.device SET pending_expires_at = now() + make_interval(days => %s) "
                    "WHERE status = 'pending' AND company_id IS NULL AND pending_expires_at IS NULL RETURNING id, serial_no",
                    [LEGACY_PENDING_DAYS])
        legacy = cur.fetchall()
        for did, sn in legacy:
            _audit(cur, 'expire_pending', str(did), {'serialNo': sn, 'days': LEGACY_PENDING_DAYS,
                                                     'reason': 'Self-registered terminal; claim it or it expires'})
    if demo:
        print(f'\n: disabled the active demo terminal DEMO-01 ({len(demo)} row). Its company, employees and '
              'punches are kept; review them if this is a production install.')
    if legacy:
        print(f'\n: {len(legacy)} self-registered pending terminal(s) expire in {LEGACY_PENDING_DAYS} days unless '
              'an install administrator activates them.')


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0006_rule_source_wording'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.AddField(model_name='device', name='source_cidr', field=models.TextField(blank=True, null=True)),
                migrations.AddField(model_name='device', name='source_learned_at', field=models.DateTimeField(blank=True, null=True)),
                migrations.AddField(model_name='device', name='source_confirmed_at', field=models.DateTimeField(blank=True, null=True)),
                migrations.AddField(
                    model_name='device', name='source_confirmed_by',
                    field=models.ForeignKey(blank=True, db_column='source_confirmed_by', null=True,
                                            on_delete=django.db.models.deletion.DO_NOTHING,
                                            related_name='devices_source_confirmed', to='hajiri.appuser')),
                migrations.AddField(model_name='device', name='last_source_ip', field=models.TextField(blank=True, null=True)),
                migrations.AddField(model_name='device', name='source_refused_ip', field=models.TextField(blank=True, null=True)),
                migrations.AddField(model_name='device', name='source_refused_at', field=models.DateTimeField(blank=True, null=True)),
                migrations.AddField(model_name='device', name='pending_expires_at', field=models.DateTimeField(blank=True, null=True)),
                migrations.AddField(model_name='devicecommand', name='delivery_nonce', field=models.BigIntegerField(blank=True, null=True)),
                migrations.CreateModel(
                    name='DeviceCommandRequest',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('command', models.TextField()),
                        ('reason', models.TextField()),
                        ('status', models.TextField(choices=[('pending', 'Pending'), ('approved', 'Approved'), ('rejected', 'Rejected'), ('cancelled', 'Cancelled')], db_default='pending')),
                        ('decided_at', models.DateTimeField(blank=True, null=True)),
                        ('decision_reason', models.TextField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='device_command_requests', to='hajiri.company')),
                        ('device', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='command_requests', to='hajiri.device')),
                        ('requested_by', models.ForeignKey(db_column='requested_by', on_delete=django.db.models.deletion.DO_NOTHING, related_name='device_command_requests', to='hajiri.appuser')),
                        ('decided_by', models.ForeignKey(blank=True, db_column='decided_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='device_command_requests_decided', to='hajiri.appuser')),
                        ('queued_command', models.ForeignKey(blank=True, db_column='command_id', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='requests', to='hajiri.devicecommand')),
                    ],
                    options={'db_table': 'device_command_request'},
                ),
                migrations.CreateModel(
                    name='PunchQuarantine',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('device_sn', models.TextField()),
                        ('vendor', models.TextField()),
                        ('device_user_pin', models.TextField()),
                        ('punched_at', models.DateTimeField()),
                        ('device_local_time', models.TextField()),
                        ('local_date', models.DateField()),
                        ('direction', models.TextField(choices=[('in', 'In'), ('out', 'Out'), ('unknown', 'Unknown')])),
                        ('verify_mode', models.TextField()),
                        ('source', models.TextField()),
                        ('raw', models.JSONField(blank=True, null=True)),
                        ('gateway_signature', models.TextField(blank=True, null=True)),
                        ('idempotency_key', models.TextField()),
                        ('reason', models.TextField(choices=[('future', 'Device clock ahead'), ('stale', 'Older than the window'), ('locked', 'Day locked by payroll')])),
                        ('detail', models.JSONField(db_default={})),
                        ('status', models.TextField(choices=[('pending', 'Pending'), ('accepted', 'Accepted'), ('rejected', 'Rejected')], db_default='pending')),
                        ('received_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('decided_at', models.DateTimeField(blank=True, null=True)),
                        ('decision_note', models.TextField(blank=True, null=True)),
                        ('punch_id', models.UUIDField(blank=True, null=True)),
                        ('company', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='punch_quarantine', to='hajiri.company')),
                        ('device', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='punch_quarantine', to='hajiri.device')),
                        ('employee', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='punch_quarantine', to='hajiri.employee')),
                        ('decided_by', models.ForeignKey(blank=True, db_column='decided_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='punch_quarantine_decisions', to='hajiri.appuser')),
                    ],
                    options={'db_table': 'punch_quarantine'},
                ),
            ],
        ),
        migrations.RunPython(secure_existing_devices, migrations.RunPython.noop),
    ]
