"""
Least-privileged roles, add-only:

- hj_ensure_punch_partition(month) creates the monthly punch_event partition (Nepal-time bounds, as the schema made them)
as the owner role, so the worker can keep creating next months' partitions once it connects as the least-privileged
runtime role, which may not run DDL. SECURITY DEFINER with a fixed search_path; it takes a date, never SQL,
and builds the name and bounds itself. The worker's job calls it instead of CREATE TABLE. The new partition gets
exactly the parent's grants (so the runtime role cannot update or delete punches through it).
- device.source_refusal_notified_at: the worker, not the gateway, tells HR about refused terminal requests, so the
  gateway's role needs no access to user data. Refusals recorded before the upgrade were already reported by the old
  gateway code, so they are marked as notified.
"""
from django.db import migrations, models

FORWARD = r"""
CREATE FUNCTION public.hj_ensure_punch_partition(p_month date) RETURNS text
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
REVOKE EXECUTE ON FUNCTION public.hj_ensure_punch_partition(date) FROM PUBLIC;
"""

BACKWARD = 'DROP FUNCTION public.hj_ensure_punch_partition(date);'


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0017_survey_respondent_key_version'),
    ]

    operations = [
        migrations.RunSQL(FORWARD, BACKWARD),
        migrations.AddField(model_name='device', name='source_refusal_notified_at',
                            field=models.DateTimeField(blank=True, null=True)),
        migrations.RunSQL('UPDATE public.device SET source_refusal_notified_at = source_refused_at '
                          'WHERE source_refused_at IS NOT NULL', migrations.RunSQL.noop),
    ]
