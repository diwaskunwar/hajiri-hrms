"""
(rest): attendance entered by hand (manual punches and attendance
uploads) is recorded with who applied it, and what passes the company's daily limit waits for a second HR user.

* attendance_change_request: one row per manual punch or upload. 'applied' rows were within the limit; 'pending' rows
  wait for approval, then become 'approved', 'rejected' or 'cancelled'. The database refuses an approval by the person
  who asked for the change, and a decided row records who decided it.

No data changes: existing punches and uploads are not touched.
"""
from django.db import migrations, models
import django.db.models.deletion
import django.db.models.functions.datetime

FORWARD = """
CREATE TABLE public.attendance_change_request (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    kind text NOT NULL,
    payload jsonb NOT NULL,
    summary jsonb DEFAULT '{}'::jsonb NOT NULL,
    reason text NOT NULL,
    requested_by uuid NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    decided_by uuid,
    decided_at timestamp with time zone,
    decision_reason text,
    result jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT attendance_change_request_pkey PRIMARY KEY (id),
    CONSTRAINT attendance_change_request_kind_check CHECK ((kind = ANY (ARRAY['manual_punch'::text, 'upload'::text]))),
    CONSTRAINT attendance_change_request_status_check CHECK ((status = ANY (ARRAY['applied'::text, 'pending'::text, 'approved'::text, 'rejected'::text, 'cancelled'::text]))),
    CONSTRAINT attendance_change_request_reason_check CHECK ((length(btrim(reason)) >= 3)),
    CONSTRAINT attendance_change_request_second_person CHECK (((status <> 'approved'::text) OR ((decided_by IS NOT NULL) AND (decided_by <> requested_by)))),
    CONSTRAINT attendance_change_request_decided CHECK (((status = ANY (ARRAY['applied'::text, 'pending'::text])) OR (decided_at IS NOT NULL))),
    CONSTRAINT attendance_change_request_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT attendance_change_request_requested_by_fkey FOREIGN KEY (requested_by) REFERENCES public.app_user(id),
    CONSTRAINT attendance_change_request_decided_by_fkey FOREIGN KEY (decided_by) REFERENCES public.app_user(id)
);
CREATE INDEX attendance_change_request_maker_idx ON public.attendance_change_request USING btree (requested_by, created_at);
CREATE INDEX attendance_change_request_pending_idx ON public.attendance_change_request USING btree (company_id, created_at)
    WHERE (status = 'pending'::text);
"""

REVERSE = """
DROP TABLE public.attendance_change_request;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0010_approval_action_override'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.CreateModel(
                    name='AttendanceChangeRequest',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('kind', models.TextField(choices=[('manual_punch', 'Manual punch'), ('upload', 'Attendance upload')])),
                        ('payload', models.JSONField()),
                        ('summary', models.JSONField(db_default={})),
                        ('reason', models.TextField()),
                        ('status', models.TextField(choices=[('applied', 'Applied'), ('pending', 'Pending'), ('approved', 'Approved'), ('rejected', 'Rejected'), ('cancelled', 'Cancelled')], db_default='pending')),
                        ('decided_at', models.DateTimeField(blank=True, null=True)),
                        ('decision_reason', models.TextField(blank=True, null=True)),
                        ('result', models.JSONField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='attendance_change_requests', to='hajiri.company')),
                        ('requested_by', models.ForeignKey(db_column='requested_by', on_delete=django.db.models.deletion.DO_NOTHING, related_name='attendance_change_requests', to='hajiri.appuser')),
                        ('decided_by', models.ForeignKey(blank=True, db_column='decided_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='attendance_change_requests_decided', to='hajiri.appuser')),
                    ],
                    options={'db_table': 'attendance_change_request'},
                ),
            ],
        ),
    ]
