"""
Payroll exceptions:

- `payroll_run.status` may be 'cancelled': a run withdrawn before lock, with a reason. Locked runs stay immutable
  (the payroll_run_locked_guard trigger is unchanged), so a locked run is never cancelled.
- `salary_component.allow_negative`: an earning that may carry a negative one-time amount (a reversal or recovery line
  that reduces gross and taxable pay). ARREARS allows it for every existing company, so dated arrears can recover an
  overpayment; nothing else changes for existing components.

Reversible: going back restores the old status list (NOT VALID, so cancelled rows already written do not block it) and
drops the column.
"""
from django.db import migrations, models

STATUSES = "'draft', 'preflight_failed', 'computed', 'reviewed', 'approved', 'locked', 'disbursed', 'filed'"

FORWARD = [
    'ALTER TABLE public.payroll_run DROP CONSTRAINT IF EXISTS payroll_run_status_check',
    f"ALTER TABLE public.payroll_run ADD CONSTRAINT payroll_run_status_check CHECK (status = ANY (ARRAY[{STATUSES}, 'cancelled']::text[]))",
]
BACKWARD = [
    'ALTER TABLE public.payroll_run DROP CONSTRAINT IF EXISTS payroll_run_status_check',
    f'ALTER TABLE public.payroll_run ADD CONSTRAINT payroll_run_status_check CHECK (status = ANY (ARRAY[{STATUSES}]::text[])) NOT VALID',
]


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0011_attendance_change_request'),
    ]

    operations = [
        migrations.AlterField(
            model_name='payrollrun',
            name='status',
            field=models.TextField(choices=[('draft', 'Draft'), ('preflight_failed', 'Preflight failed'), ('computed', 'Computed'), ('reviewed', 'Reviewed'), ('approved', 'Approved'), ('locked', 'Locked'), ('disbursed', 'Disbursed'), ('filed', 'Filed'), ('cancelled', 'Cancelled')], db_default='draft'),
        ),
        migrations.RunSQL(FORWARD, BACKWARD),
        migrations.AddField(
            model_name='salarycomponent',
            name='allow_negative',
            field=models.BooleanField(db_default=False),
        ),
        migrations.RunSQL("UPDATE public.salary_component SET allow_negative = true WHERE code = 'ARREARS' AND NOT allow_negative",
                          migrations.RunSQL.noop),
    ]
