"""
Audit-log and punch-log integrity. Add-only: the unkeyed hash chain and its
trigger stay byte for byte as they were.

- audit_log.row_mac: a keyed MAC (the audit-MAC subkey of the data keyring, computed by the application) chained to the
  previous row. The database never holds the key, so whoever can write the database still cannot forge the chain.
- hj_audit_head() / hj_audit_append(...): SECURITY DEFINER, owned by the schema owner, the only way the least-privileged
  roles append audit rows. The chain lock is taken before the new row's id is drawn, so ids follow the chain order and
  concurrent writers cannot fork it (the trigger alone drew the id first).
- Statement-level TRUNCATE guards on audit_log, punch_event and its partitions (new ones too, through
  hj_ensure_punch_partition), audit_chain_checkpoint and security_alert. The test runner's flush sets
  hajiri.maintenance_truncate for the transaction; only a role allowed to TRUNCATE at all (the owner) can do the same.
- security_alert, hj_security_alert() and the DDL event-trigger functions hj_record_ddl() / hj_record_drop(); the event
  triggers themselves need a superuser, so they are not created here.
- gateway_audit_event: the gateway queues what it would audit and the worker appends it, so the gateway needs neither
  the data keyring (for the MAC) nor any access to audit_log.
- audit_chain_checkpoint and the cut-over: the head row at upgrade time, and every earlier row whose link or unkeyed hash
  does not check out (forks from the old race, rows written under another session time zone). The verifier accepts
  those and requires a linear chain, with MACs, after the cut-over.
"""
from django.db import migrations, models
from django.db.models.functions import Now

WATCHED = (r'public\.(audit_log|audit_chain_checkpoint|security_alert|punch_event|forbid_mutation|hj_audit_|'
           r'hj_accept_audit_row|hj_forbid_truncate|hj_record_|hj_security_alert|hj_ensure_punch_partition|hj_watched)')

CUTOVER = r"""
-- Cut-over: every row whose link or unkeyed hash does not check out today is a historical fork the verifier accepts.
INSERT INTO public.audit_chain_checkpoint (kind, audit_id, row_hash, detail)
SELECT 'fork', id, row_hash, jsonb_build_object('linkOk', prev_hash = expected_prev, 'hashOk', row_hash = expected_hash)
FROM (SELECT id, prev_hash, row_hash,
             coalesce(lag(row_hash) OVER (ORDER BY id), repeat('0', 64)) AS expected_prev,
             encode(sha256(convert_to(prev_hash || '|' || occurred_at::text || '|' || coalesce(actor_id::text, '') || '|'
                   || action || '|' || table_name || '|' || coalesce(row_id, '') || '|' || coalesce(before::text, '')
                   || '|' || coalesce(after::text, ''), 'UTF8')), 'hex') AS expected_hash
      FROM public.audit_log) t
WHERE prev_hash <> expected_prev OR row_hash <> expected_hash;

INSERT INTO public.audit_chain_checkpoint (kind, audit_id, row_hash, detail)
SELECT 'cutover', coalesce((SELECT max(id) FROM public.audit_log), 0),
       (SELECT row_hash FROM public.audit_log ORDER BY id DESC LIMIT 1),
       jsonb_build_object('rows', (SELECT count(*) FROM public.audit_log),
                          'forks', (SELECT count(*) FROM public.audit_chain_checkpoint WHERE kind = 'fork'));
"""

FORWARD = r"""
SET LOCAL TIME ZONE 'UTC';

CREATE FUNCTION public.hj_watched(identity text) RETURNS boolean LANGUAGE sql IMMUTABLE
    AS $$ SELECT identity ~ '""" + WATCHED + r"""' $$;

-- Alerts. Written only through SECURITY DEFINER functions: the runtime role may read them and set
-- notified_at, never add, change or remove one.
CREATE FUNCTION public.hj_security_alert(p_kind text, p_detail jsonb) RETURNS bigint
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public
    AS $$
DECLARE
  new_id bigint;
BEGIN
  IF p_kind IS NULL OR p_kind !~ '^[a-z][a-z_]{0,39}$' THEN
    RAISE EXCEPTION 'invalid security alert kind';
  END IF;
  INSERT INTO public.security_alert (kind, actor, detail) VALUES (p_kind, session_user, p_detail) RETURNING id INTO new_id;
  RETURN new_id;
END $$;

-- DDL alerts: called by the event triggers hj_ddl_alert / hj_drop_alert (created by a superuser). Privilege
-- changes (GRANT, REVOKE) carry no object identity; the nightly verifier checks the runtime role's privileges instead.
CREATE FUNCTION public.hj_record_ddl() RETURNS event_trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public
    AS $$
DECLARE
  r record;
BEGIN
  IF to_regclass('public.security_alert') IS NULL THEN
    RETURN;
  END IF;
  FOR r IN SELECT * FROM pg_event_trigger_ddl_commands() LOOP
    CONTINUE WHEN r.object_identity IS NULL OR NOT public.hj_watched(r.object_identity);
    -- The monthly punch partition and its TRUNCATE guard (hj_ensure_punch_partition).
    CONTINUE WHEN r.command_tag = 'CREATE TABLE' AND r.object_identity ~ '^public\.punch_event_[0-9]{4}_[0-9]{2}$';
    CONTINUE WHEN r.command_tag = 'CREATE TRIGGER'
                  AND r.object_identity ~ '^hj_no_truncate on public\.punch_event_[0-9]{4}_[0-9]{2}$';
    INSERT INTO public.security_alert (kind, command_tag, object_identity, actor, detail)
    VALUES ('ddl', r.command_tag, r.object_identity, session_user, jsonb_build_object('objectType', r.object_type));
  END LOOP;
END $$;

CREATE FUNCTION public.hj_record_drop() RETURNS event_trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public
    AS $$
DECLARE
  r record;
BEGIN
  IF to_regclass('public.security_alert') IS NULL THEN
    RETURN;
  END IF;
  FOR r IN SELECT * FROM pg_event_trigger_dropped_objects() LOOP
    CONTINUE WHEN r.object_type = 'type' OR r.object_identity IS NULL OR NOT public.hj_watched(r.object_identity);
    INSERT INTO public.security_alert (kind, command_tag, object_identity, actor, detail)
    VALUES ('ddl', 'DROP', r.object_identity, session_user, jsonb_build_object('objectType', r.object_type));
  END LOOP;
END $$;

-- TRUNCATE guards. TRUNCATE skips the row-level append-only triggers; the least-privileged roles may not TRUNCATE at
-- all, and these stop the owner or an operator by accident.
CREATE FUNCTION public.hj_forbid_truncate() RETURNS trigger LANGUAGE plpgsql
    AS $$
BEGIN
  IF current_setting('hajiri.maintenance_truncate', true) = 'on' THEN
    RETURN NULL;
  END IF;
  RAISE EXCEPTION '% is append-only; TRUNCATE is not allowed', TG_TABLE_NAME;
END $$;

CREATE TRIGGER audit_chain_checkpoint_immutable BEFORE DELETE OR UPDATE ON public.audit_chain_checkpoint
    FOR EACH ROW EXECUTE FUNCTION public.forbid_mutation();

DO $guards$
DECLARE
  r record;
BEGIN
  FOR r IN SELECT unnest(ARRAY['public.audit_log', 'public.punch_event', 'public.audit_chain_checkpoint',
                               'public.security_alert'])::regclass AS rel
           UNION ALL SELECT inhrelid::regclass FROM pg_inherits WHERE inhparent = 'public.punch_event'::regclass
  LOOP
    EXECUTE format('CREATE TRIGGER hj_no_truncate BEFORE TRUNCATE ON %s FOR EACH STATEMENT '
                   'EXECUTE FUNCTION public.hj_forbid_truncate()', r.rel);
  END LOOP;
END
$guards$;

CREATE OR REPLACE FUNCTION public.hj_ensure_punch_partition(p_month date) RETURNS text
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public
    AS $$
DECLARE
  first date := date_trunc('month', p_month)::date;
  name text := format('punch_event_%s', to_char(first, 'YYYY_MM'));
  g record;
BEGIN
  IF to_regclass('public.' || name) IS NOT NULL THEN
    RETURN NULL;
  END IF;
  EXECUTE format('CREATE TABLE public.%I PARTITION OF public.punch_event FOR VALUES FROM (%L) TO (%L)', name,
                 first::text || ' 00:00:00+05:45', (first + interval '1 month')::date::text || ' 00:00:00+05:45');
  EXECUTE format('CREATE TRIGGER hj_no_truncate BEFORE TRUNCATE ON public.%I FOR EACH STATEMENT '
                 'EXECUTE FUNCTION public.hj_forbid_truncate()', name);
  -- Exactly the parent's grants: default privileges would otherwise let the runtime role update or delete punches
  -- through the partition itself.
  FOR g IN SELECT DISTINCT a.grantee FROM pg_class c, aclexplode(c.relacl) a
           WHERE c.oid = format('public.%I', name)::regclass AND a.grantee <> c.relowner LOOP
    EXECUTE format('REVOKE ALL ON public.%I FROM %s', name,
                   CASE WHEN g.grantee = 0 THEN 'PUBLIC' ELSE g.grantee::regrole::text END);
  END LOOP;
  FOR g IN SELECT a.grantee, string_agg(DISTINCT a.privilege_type, ', ') AS privs
           FROM pg_class c, aclexplode(c.relacl) a
           WHERE c.oid = 'public.punch_event'::regclass AND a.grantee <> c.relowner GROUP BY a.grantee LOOP
    EXECUTE format('GRANT %s ON public.%I TO %s', g.privs, name,
                   CASE WHEN g.grantee = 0 THEN 'PUBLIC' ELSE g.grantee::regrole::text END);
  END LOOP;
  RETURN name;
END $$;

-- The audit entry points. hj_audit_head() takes the chain lock and returns the head a new row's MAC must chain to, with
-- the database clock for its timestamp. hj_audit_append() appends under the same lock (held to the end of the
-- transaction, so the new id is drawn after every earlier row committed) and returns the new head; computed against
-- another head or in another transaction, it appends nothing and returns the head to compute against instead.
CREATE FUNCTION public.hj_audit_head(OUT head_id bigint, OUT head_hash text, OUT head_mac text, OUT db_now timestamptz)
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public
    AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext('audit_log_chain'));
  SELECT a.id, a.row_hash, a.row_mac INTO head_id, head_hash, head_mac FROM public.audit_log a ORDER BY a.id DESC LIMIT 1;
  db_now := now();
END $$;

CREATE FUNCTION public.hj_audit_append(p_head_id bigint, p_occurred_at timestamptz, p_actor uuid, p_action text,
                                       p_table text, p_row_id text, p_before jsonb, p_after jsonb, p_mac text,
                                       OUT new_id bigint, OUT head_id bigint, OUT head_hash text, OUT head_mac text,
                                       OUT db_now timestamptz)
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public SET TimeZone = 'UTC'
    AS $$
BEGIN
  PERFORM pg_advisory_xact_lock(hashtext('audit_log_chain'));
  SELECT a.id, a.row_hash, a.row_mac INTO head_id, head_hash, head_mac FROM public.audit_log a ORDER BY a.id DESC LIMIT 1;
  db_now := now();
  IF head_id IS DISTINCT FROM p_head_id OR p_occurred_at IS DISTINCT FROM db_now THEN
    RETURN;
  END IF;
  IF p_mac IS NULL OR p_mac !~ '^k[0-9]{1,3}:[0-9a-f]{64}$' THEN
    RAISE EXCEPTION 'audit row MAC missing or malformed';
  END IF;
  -- prev_hash and row_hash: the audit_log_chain trigger, unchanged (here always computed in UTC).
  INSERT INTO public.audit_log (occurred_at, actor_id, action, table_name, row_id, before, after, prev_hash, row_hash,
                                row_mac)
  VALUES (db_now, p_actor, p_action, p_table, p_row_id, p_before, p_after, '', '', p_mac)
  RETURNING id, row_hash INTO new_id, head_hash;
  head_id := new_id;
  head_mac := p_mac;
END $$;

-- An operator accepts an explained row (manage.py verify_audit_chain --accept). Only through here for the runtime role,
-- which may not insert checkpoints itself; every acceptance raises an alert, and the verifier honours it only once a
-- MAC-protected audit row confirms it (which needs the data key, not just database access).
CREATE FUNCTION public.hj_accept_audit_row(p_audit_id bigint, p_detail jsonb) RETURNS bigint
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public
    AS $$
DECLARE
  hash text;
  new_id bigint;
BEGIN
  SELECT row_hash INTO hash FROM public.audit_log WHERE id = p_audit_id;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'no audit row %', p_audit_id;
  END IF;
  INSERT INTO public.audit_chain_checkpoint (kind, audit_id, row_hash, detail)
  VALUES ('accepted', p_audit_id, hash, coalesce(p_detail, '{}'::jsonb)) RETURNING id INTO new_id;
  PERFORM public.hj_security_alert('audit_accept', jsonb_build_object('auditId', p_audit_id, 'rowHash', hash)
                                                     || coalesce(p_detail, '{}'::jsonb));
  RETURN new_id;
END $$;

REVOKE EXECUTE ON FUNCTION public.hj_security_alert(text, jsonb), public.hj_audit_head(),
    public.hj_audit_append(bigint, timestamptz, uuid, text, text, text, jsonb, jsonb, text),
    public.hj_accept_audit_row(bigint, jsonb) FROM PUBLIC;

""" + CUTOVER


BACKWARD = r"""
DO $guards$
DECLARE
  r record;
BEGIN
  FOR r IN SELECT tgrelid::regclass AS rel FROM pg_trigger WHERE tgname = 'hj_no_truncate' LOOP
    EXECUTE format('DROP TRIGGER hj_no_truncate ON %s', r.rel);
  END LOOP;
END
$guards$;
DROP TRIGGER audit_chain_checkpoint_immutable ON public.audit_chain_checkpoint;
DROP FUNCTION public.hj_accept_audit_row(bigint, jsonb);
DROP FUNCTION public.hj_audit_append(bigint, timestamptz, uuid, text, text, text, jsonb, jsonb, text);
DROP FUNCTION public.hj_audit_head();
DROP FUNCTION public.hj_record_drop();
DROP FUNCTION public.hj_record_ddl();
DROP FUNCTION public.hj_security_alert(text, jsonb);
DROP FUNCTION public.hj_watched(text);
CREATE OR REPLACE FUNCTION public.hj_ensure_punch_partition(p_month date) RETURNS text
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public
    AS $$
DECLARE
  first date := date_trunc('month', p_month)::date;
  name text := format('punch_event_%s', to_char(first, 'YYYY_MM'));
  g record;
BEGIN
  IF to_regclass('public.' || name) IS NOT NULL THEN
    RETURN NULL;
  END IF;
  EXECUTE format('CREATE TABLE public.%I PARTITION OF public.punch_event FOR VALUES FROM (%L) TO (%L)', name,
                 first::text || ' 00:00:00+05:45', (first + interval '1 month')::date::text || ' 00:00:00+05:45');
  FOR g IN SELECT DISTINCT a.grantee FROM pg_class c, aclexplode(c.relacl) a
           WHERE c.oid = format('public.%I', name)::regclass AND a.grantee <> c.relowner LOOP
    EXECUTE format('REVOKE ALL ON public.%I FROM %s', name,
                   CASE WHEN g.grantee = 0 THEN 'PUBLIC' ELSE g.grantee::regrole::text END);
  END LOOP;
  FOR g IN SELECT a.grantee, string_agg(DISTINCT a.privilege_type, ', ') AS privs
           FROM pg_class c, aclexplode(c.relacl) a
           WHERE c.oid = 'public.punch_event'::regclass AND a.grantee <> c.relowner GROUP BY a.grantee LOOP
    EXECUTE format('GRANT %s ON public.%I TO %s', g.privs, name,
                   CASE WHEN g.grantee = 0 THEN 'PUBLIC' ELSE g.grantee::regrole::text END);
  END LOOP;
  RETURN name;
END $$;
DROP FUNCTION public.hj_forbid_truncate();
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0018_least_privilege_roles'),
    ]

    operations = [
        migrations.AddField(model_name='auditlog', name='row_mac', field=models.TextField(blank=True, null=True)),
        migrations.CreateModel(
            name='AuditChainCheckpoint',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('kind', models.TextField(choices=[('cutover', 'Cutover'), ('fork', 'Fork'), ('accepted', 'Accepted')])),
                ('audit_id', models.BigIntegerField()),
                ('row_hash', models.TextField(blank=True, null=True)),
                ('detail', models.JSONField(blank=True, null=True)),
                ('created_at', models.DateTimeField(db_default=Now())),
            ],
            options={
                'db_table': 'audit_chain_checkpoint',
                'indexes': [models.Index(fields=['audit_id'], name='audit_chain_checkpoint_audit')],
            },
        ),
        migrations.CreateModel(
            name='SecurityAlert',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('occurred_at', models.DateTimeField(db_default=Now())),
                ('kind', models.TextField()),
                ('command_tag', models.TextField(blank=True, null=True)),
                ('object_identity', models.TextField(blank=True, null=True)),
                ('actor', models.TextField(blank=True, null=True)),
                ('detail', models.JSONField(blank=True, null=True)),
                ('notified_at', models.DateTimeField(blank=True, null=True)),
            ],
            options={'db_table': 'security_alert'},
        ),
        migrations.CreateModel(
            name='GatewayAuditEvent',
            fields=[
                ('id', models.BigAutoField(primary_key=True, serialize=False)),
                ('occurred_at', models.DateTimeField(db_default=Now())),
                ('action', models.TextField()),
                ('table_name', models.TextField()),
                ('row_id', models.TextField(blank=True, null=True)),
                ('after', models.JSONField(blank=True, null=True)),
            ],
            options={'db_table': 'gateway_audit_event'},
        ),
        migrations.RunSQL(FORWARD, BACKWARD),
    ]
