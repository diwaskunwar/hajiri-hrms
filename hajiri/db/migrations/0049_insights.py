"""
Insights (Phase 5).

* dashboard_layout: the cards each person chose for their dashboard, per company.
* report_schedule: saved reports sent automatically (daily, weekly, monthly) to chosen people.

Add-only. Reversible.
"""
import django.contrib.postgres.fields
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
CREATE TABLE public.dashboard_layout (
    user_id uuid NOT NULL,
    company_id uuid NOT NULL,
    widgets text[] DEFAULT '{}'::text[] NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT dashboard_layout_pkey PRIMARY KEY (user_id, company_id),
    CONSTRAINT dashboard_layout_widgets_check CHECK ((cardinality(widgets) <= 30)),
    CONSTRAINT dashboard_layout_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.app_user(id) ON DELETE CASCADE,
    CONSTRAINT dashboard_layout_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id) ON DELETE CASCADE
);

CREATE TABLE public.report_schedule (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    report_id uuid NOT NULL,
    frequency text NOT NULL,
    weekday smallint,
    day_of_month smallint,
    recipients uuid[] DEFAULT '{}'::uuid[] NOT NULL,
    next_run_on date NOT NULL,
    last_run_at timestamp with time zone,
    last_file_id uuid,
    last_error text,
    active boolean DEFAULT true NOT NULL,
    created_by uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT report_schedule_pkey PRIMARY KEY (id),
    CONSTRAINT report_schedule_frequency_check CHECK ((frequency = ANY (ARRAY['daily'::text, 'weekly'::text, 'monthly'::text]))),
    CONSTRAINT report_schedule_weekday_check CHECK (((frequency <> 'weekly'::text) OR ((weekday >= 0) AND (weekday <= 6)))),
    CONSTRAINT report_schedule_day_check CHECK (((frequency <> 'monthly'::text) OR ((day_of_month >= 1) AND (day_of_month <= 28)))),
    CONSTRAINT report_schedule_recipients_check CHECK (((cardinality(recipients) >= 1) AND (cardinality(recipients) <= 50))),
    CONSTRAINT report_schedule_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT report_schedule_report_id_fkey FOREIGN KEY (report_id) REFERENCES public.saved_report(id) ON DELETE CASCADE,
    CONSTRAINT report_schedule_last_file_id_fkey FOREIGN KEY (last_file_id) REFERENCES public.stored_file(id),
    CONSTRAINT report_schedule_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id)
);
CREATE INDEX report_schedule_due_idx ON public.report_schedule USING btree (next_run_on) WHERE active;
"""

REVERSE = """
DROP TABLE public.report_schedule;
DROP TABLE public.dashboard_layout;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0048_work'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[

                migrations.CreateModel(
                    name='DashboardLayout',
                    fields=[
                        ('pk', models.CompositePrimaryKey('user_id', 'company_id', blank=True, editable=False, primary_key=True, serialize=False)),
                        ('widgets', django.contrib.postgres.fields.ArrayField(base_field=models.TextField(), db_default=[])),
                        ('updated_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.company')),
                        ('user', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'dashboard_layout',
                    },
                ),
                migrations.CreateModel(
                    name='ReportSchedule',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('frequency', models.TextField(choices=[('daily', 'Every day'), ('weekly', 'Every week'), ('monthly', 'Every month')])),
                        ('weekday', models.SmallIntegerField(blank=True, null=True)),
                        ('day_of_month', models.SmallIntegerField(blank=True, null=True)),
                        ('recipients', django.contrib.postgres.fields.ArrayField(base_field=models.UUIDField(), db_default=[])),
                        ('next_run_on', models.DateField()),
                        ('last_run_at', models.DateTimeField(blank=True, null=True)),
                        ('last_error', models.TextField(blank=True, null=True)),
                        ('active', models.BooleanField(db_default=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='report_schedules', to='hajiri.company')),
                        ('created_by', models.ForeignKey(db_column='created_by', on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                        ('last_file', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.storedfile')),
                        ('report', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='schedules', to='hajiri.savedreport')),
                    ],
                    options={
                        'db_table': 'report_schedule',
                    },
                ),
            ],
        ),
    ]
