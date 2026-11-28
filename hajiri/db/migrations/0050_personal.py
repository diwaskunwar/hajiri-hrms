"""
Per-person settings (0050_personal).

* employee_attendance_rule: one person's own grace, windows and thresholds; empty values use their shift's.
* employee_contract: employment terms over time (probation, permanent, fixed-term and renewals, part-time, casual,
  intern, consultant).
* push_subscription, push_key: Web Push devices per account and the server's VAPID key pair (private key encrypted).

Add-only. Reversible.
"""
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
CREATE TABLE public.employee_attendance_rule (
    employee_id uuid NOT NULL,
    company_id uuid NOT NULL,
    grace_in_min smallint,
    grace_out_min smallint,
    early_in_window_min smallint,
    late_out_window_min smallint,
    half_day_threshold_min smallint,
    absent_threshold_min smallint,
    break_minutes smallint,
    note text,
    updated_by uuid,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT employee_attendance_rule_pkey PRIMARY KEY (employee_id),
    CONSTRAINT employee_attendance_rule_grace_in_min_check CHECK (((grace_in_min IS NULL) OR ((grace_in_min >= 0) AND (grace_in_min <= 720)))),
    CONSTRAINT employee_attendance_rule_grace_out_min_check CHECK (((grace_out_min IS NULL) OR ((grace_out_min >= 0) AND (grace_out_min <= 720)))),
    CONSTRAINT employee_attendance_rule_early_in_window_min_check CHECK (((early_in_window_min IS NULL) OR ((early_in_window_min >= 0) AND (early_in_window_min <= 720)))),
    CONSTRAINT employee_attendance_rule_late_out_window_min_check CHECK (((late_out_window_min IS NULL) OR ((late_out_window_min >= 0) AND (late_out_window_min <= 720)))),
    CONSTRAINT employee_attendance_rule_half_day_threshold_min_check CHECK (((half_day_threshold_min IS NULL) OR ((half_day_threshold_min >= 0) AND (half_day_threshold_min <= 720)))),
    CONSTRAINT employee_attendance_rule_absent_threshold_min_check CHECK (((absent_threshold_min IS NULL) OR ((absent_threshold_min >= 0) AND (absent_threshold_min <= 720)))),
    CONSTRAINT employee_attendance_rule_break_minutes_check CHECK (((break_minutes IS NULL) OR ((break_minutes >= 0) AND (break_minutes <= 720)))),
    CONSTRAINT employee_attendance_rule_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES public.employee(id) ON DELETE CASCADE,
    CONSTRAINT employee_attendance_rule_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT employee_attendance_rule_updated_by_fkey FOREIGN KEY (updated_by) REFERENCES public.app_user(id)
);

CREATE TABLE public.employee_contract (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    employee_id uuid NOT NULL,
    kind text NOT NULL,
    start_date date NOT NULL,
    end_date date,
    note text,
    file_id uuid,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT employee_contract_pkey PRIMARY KEY (id),
    CONSTRAINT employee_contract_kind_check CHECK ((kind = ANY (ARRAY['probation'::text, 'permanent'::text, 'fixed_term'::text, 'part_time'::text, 'casual'::text, 'intern'::text, 'consultant'::text]))),
    CONSTRAINT employee_contract_dates_check CHECK (((end_date IS NULL) OR (end_date >= start_date))),
    CONSTRAINT employee_contract_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT employee_contract_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES public.employee(id) ON DELETE CASCADE,
    CONSTRAINT employee_contract_file_id_fkey FOREIGN KEY (file_id) REFERENCES public.stored_file(id),
    CONSTRAINT employee_contract_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id)
);
CREATE INDEX employee_contract_employee_idx ON public.employee_contract USING btree (employee_id, start_date);

CREATE TABLE public.push_subscription (
    id uuid DEFAULT uuidv7() NOT NULL,
    user_id uuid NOT NULL,
    endpoint text NOT NULL,
    p256dh text NOT NULL,
    auth text NOT NULL,
    user_agent text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    last_used_at timestamp with time zone,
    CONSTRAINT push_subscription_pkey PRIMARY KEY (id),
    CONSTRAINT push_subscription_endpoint_key UNIQUE (endpoint),
    CONSTRAINT push_subscription_endpoint_check CHECK (((length(endpoint) <= 2000) AND (endpoint ~~ 'https://%'::text))),
    CONSTRAINT push_subscription_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.app_user(id) ON DELETE CASCADE
);
CREATE INDEX push_subscription_user_idx ON public.push_subscription USING btree (user_id);

CREATE TABLE public.push_key (
    id smallint NOT NULL,
    public_key text NOT NULL,
    private_key_enc bytea NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT push_key_pkey PRIMARY KEY (id),
    CONSTRAINT push_key_one_row CHECK ((id = 1))
);
"""

REVERSE = """
DROP TABLE public.push_key;
DROP TABLE public.push_subscription;
DROP TABLE public.employee_contract;
DROP TABLE public.employee_attendance_rule;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0049_insights'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[

                migrations.CreateModel(
                    name='PushKey',
                    fields=[
                        ('id', models.SmallIntegerField(primary_key=True, serialize=False)),
                        ('public_key', models.TextField()),
                        ('private_key_enc', models.BinaryField()),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                    ],
                    options={
                        'db_table': 'push_key',
                    },
                ),
                migrations.CreateModel(
                    name='EmployeeAttendanceRule',
                    fields=[
                        ('employee', models.OneToOneField(on_delete=django.db.models.deletion.DO_NOTHING, primary_key=True, related_name='attendance_rule', serialize=False, to='hajiri.employee')),
                        ('grace_in_min', models.SmallIntegerField(blank=True, null=True)),
                        ('grace_out_min', models.SmallIntegerField(blank=True, null=True)),
                        ('early_in_window_min', models.SmallIntegerField(blank=True, null=True)),
                        ('late_out_window_min', models.SmallIntegerField(blank=True, null=True)),
                        ('half_day_threshold_min', models.SmallIntegerField(blank=True, null=True)),
                        ('absent_threshold_min', models.SmallIntegerField(blank=True, null=True)),
                        ('break_minutes', models.SmallIntegerField(blank=True, null=True)),
                        ('note', models.TextField(blank=True, null=True)),
                        ('updated_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.company')),
                        ('updated_by', models.ForeignKey(blank=True, db_column='updated_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'employee_attendance_rule',
                    },
                ),
                migrations.CreateModel(
                    name='EmployeeContract',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('kind', models.TextField(choices=[('probation', 'Probation'), ('permanent', 'Permanent'), ('fixed_term', 'Fixed-term contract'), ('part_time', 'Part-time'), ('casual', 'Casual / daily wage'), ('intern', 'Intern / trainee'), ('consultant', 'Consultant')])),
                        ('start_date', models.DateField()),
                        ('end_date', models.DateField(blank=True, null=True)),
                        ('note', models.TextField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='employee_contracts', to='hajiri.company')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                        ('employee', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='contracts', to='hajiri.employee')),
                        ('file', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.storedfile')),
                    ],
                    options={
                        'db_table': 'employee_contract',
                    },
                ),
                migrations.CreateModel(
                    name='PushSubscription',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('endpoint', models.TextField(unique=True)),
                        ('p256dh', models.TextField()),
                        ('auth', models.TextField()),
                        ('user_agent', models.TextField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('last_used_at', models.DateTimeField(blank=True, null=True)),
                        ('user', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='push_subscriptions', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'push_subscription',
                    },
                ),
            ],
        ),
    ]
