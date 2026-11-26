"""
Holiday changes that reach locked payroll become adjustment items.

holiday_adjustment: one row per employee, day and kind, written by the recompute worker when a holiday change (added,
changed, cancelled, published, a branch moving district) would change
- a day whose attendance payroll has locked (kind locked_day: the stored day and what it would be now), or
- the day type of overtime already approved or paid (kind ot_slip).
The locked day, the slip and the payslip are never rewritten. An item is settled through a later payroll run (an
ARREARS one-time input: paid_by_run and resolution record it) or dismissed with a reason, or closed by itself when a
later change puts the day back as payroll has it. The database allows one open item per employee, day and kind, and a
closed item records how (resolution) and when. notified_at: when HR and payroll admins were told about it.

No data changes: items appear only for holiday changes made after this migration.
"""
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
CREATE TABLE public.holiday_adjustment (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    employee_id uuid NOT NULL,
    local_date date NOT NULL,
    kind text NOT NULL,
    reason text NOT NULL,
    status text DEFAULT 'open'::text NOT NULL,
    attendance_day_id uuid,
    ot_slip_id uuid,
    paid_by_run_id uuid,
    before jsonb NOT NULL,
    after jsonb NOT NULL,
    effect text NOT NULL,
    resolution jsonb,
    resolved_at timestamp with time zone,
    resolved_by uuid,
    notified_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT holiday_adjustment_pkey PRIMARY KEY (id),
    CONSTRAINT holiday_adjustment_kind_check CHECK ((kind = ANY (ARRAY['locked_day'::text, 'ot_slip'::text]))),
    CONSTRAINT holiday_adjustment_status_check CHECK ((status = ANY (ARRAY['open'::text, 'arrears'::text, 'dismissed'::text]))),
    CONSTRAINT holiday_adjustment_resolved CHECK (((status = 'open'::text) = (resolved_at IS NULL))),
    CONSTRAINT holiday_adjustment_resolution CHECK (((status = 'open'::text) OR (resolution IS NOT NULL))),
    CONSTRAINT holiday_adjustment_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT holiday_adjustment_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES public.employee(id),
    CONSTRAINT holiday_adjustment_attendance_day_id_fkey FOREIGN KEY (attendance_day_id) REFERENCES public.attendance_day(id),
    CONSTRAINT holiday_adjustment_ot_slip_id_fkey FOREIGN KEY (ot_slip_id) REFERENCES public.ot_slip(id),
    CONSTRAINT holiday_adjustment_paid_by_run_id_fkey FOREIGN KEY (paid_by_run_id) REFERENCES public.payroll_run(id),
    CONSTRAINT holiday_adjustment_resolved_by_fkey FOREIGN KEY (resolved_by) REFERENCES public.app_user(id)
);
CREATE UNIQUE INDEX holiday_adjustment_open_once ON public.holiday_adjustment USING btree (employee_id, local_date, kind)
    WHERE (status = 'open'::text);
CREATE INDEX holiday_adjustment_company_open_idx ON public.holiday_adjustment USING btree (company_id, local_date)
    WHERE (status = 'open'::text);
"""

REVERSE = """
DROP TABLE public.holiday_adjustment;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0032_labour_public_holiday_min'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.CreateModel(
                    name='HolidayAdjustment',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('local_date', models.DateField()),
                        ('kind', models.TextField(choices=[('locked_day', 'Attendance day locked by payroll'), ('ot_slip', 'Overtime already approved or paid')])),
                        ('reason', models.TextField()),
                        ('status', models.TextField(choices=[('open', 'Open'), ('arrears', 'Settled through a payroll run'), ('dismissed', 'Dismissed')], db_default='open')),
                        ('before', models.JSONField()),
                        ('after', models.JSONField()),
                        ('effect', models.TextField()),
                        ('resolution', models.JSONField(blank=True, null=True)),
                        ('resolved_at', models.DateTimeField(blank=True, null=True)),
                        ('notified_at', models.DateTimeField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('updated_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('attendance_day', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='holiday_adjustments', to='hajiri.attendanceday')),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='holiday_adjustments', to='hajiri.company')),
                        ('employee', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='holiday_adjustments', to='hajiri.employee')),
                        ('ot_slip', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='holiday_adjustments', to='hajiri.otslip')),
                        ('paid_by_run', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='holiday_adjustments', to='hajiri.payrollrun')),
                        ('resolved_by', models.ForeignKey(blank=True, db_column='resolved_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='holiday_adjustments_as_resolved_by', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'holiday_adjustment',
                    },
                ),
            ],
        ),
    ]
