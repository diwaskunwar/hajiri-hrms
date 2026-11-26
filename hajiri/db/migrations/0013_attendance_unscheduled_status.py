"""
No pay without a schedule:
`attendance_day.status` may be 'Unscheduled', a working day of an employed person that nothing schedules (no shift
assignment, roster row or approved shift change). Days already stored keep their status; locked days are never
rewritten. Unlocked days are reclassified when they are next recalculated.

Reversible: going back restores the old status list (NOT VALID, so Unscheduled rows already written do not block it).
"""
from django.db import migrations, models

STATUSES = "'OffShift', 'Holiday', 'WeeklyOff', 'OnLeave', 'Present', 'HalfDay', 'HalfDayLeave', 'Absent', 'Incomplete', 'WFH'"

FORWARD = [
    'ALTER TABLE public.attendance_day DROP CONSTRAINT IF EXISTS attendance_day_status_check',
    f"ALTER TABLE public.attendance_day ADD CONSTRAINT attendance_day_status_check CHECK (status = ANY (ARRAY[{STATUSES}, 'Unscheduled']::text[]))",
]
BACKWARD = [
    'ALTER TABLE public.attendance_day DROP CONSTRAINT IF EXISTS attendance_day_status_check',
    f'ALTER TABLE public.attendance_day ADD CONSTRAINT attendance_day_status_check CHECK (status = ANY (ARRAY[{STATUSES}]::text[])) NOT VALID',
]


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0012_payroll_run_cancel_and_reversal_lines'),
    ]

    operations = [
        migrations.AlterField(
            model_name='attendanceday',
            name='status',
            field=models.TextField(choices=[('OffShift', 'Off shift'), ('Holiday', 'Holiday'), ('WeeklyOff', 'Weekly off'), ('OnLeave', 'On leave'), ('Present', 'Present'), ('HalfDay', 'Half day'), ('HalfDayLeave', 'Half day leave'), ('Absent', 'Absent'), ('Incomplete', 'Incomplete'), ('WFH', 'Work from home'), ('Unscheduled', 'Unscheduled')]),
        ),
        migrations.RunSQL(FORWARD, BACKWARD),
    ]
