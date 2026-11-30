"""
Scheduled reports can send a ready-made report too (daily attendance, overtime register, headcount, ...), not only a
saved report from the builder.

* report_schedule.builtin: the ready-made report's key (for example 'attendance:daily'); report_id is then empty.
  Exactly one of the two is set.
* day_of_month 0 means the last day of the month (monthly schedules), next to 1 to 28.

Add-only. Reversible (schedules of ready-made reports are removed on the way back).
"""
from django.db import migrations, models

FORWARD = """
ALTER TABLE public.report_schedule ALTER COLUMN report_id DROP NOT NULL;
ALTER TABLE public.report_schedule ADD COLUMN builtin text;
ALTER TABLE public.report_schedule ADD CONSTRAINT report_schedule_builtin_check
    CHECK ((builtin IS NULL) OR ((char_length(builtin) >= 3) AND (char_length(builtin) <= 60)));
ALTER TABLE public.report_schedule ADD CONSTRAINT report_schedule_one_report_check
    CHECK ((report_id IS NULL) <> (builtin IS NULL));
ALTER TABLE public.report_schedule DROP CONSTRAINT report_schedule_day_check;
ALTER TABLE public.report_schedule ADD CONSTRAINT report_schedule_day_check
    CHECK ((frequency <> 'monthly'::text) OR ((day_of_month >= 0) AND (day_of_month <= 28)));
"""

REVERSE = """
DELETE FROM public.report_schedule WHERE builtin IS NOT NULL;
UPDATE public.report_schedule SET day_of_month = 28 WHERE day_of_month = 0;
ALTER TABLE public.report_schedule DROP CONSTRAINT report_schedule_day_check;
ALTER TABLE public.report_schedule ADD CONSTRAINT report_schedule_day_check
    CHECK ((frequency <> 'monthly'::text) OR ((day_of_month >= 1) AND (day_of_month <= 28)));
ALTER TABLE public.report_schedule DROP CONSTRAINT report_schedule_one_report_check;
ALTER TABLE public.report_schedule DROP CONSTRAINT report_schedule_builtin_check;
ALTER TABLE public.report_schedule DROP COLUMN builtin;
ALTER TABLE public.report_schedule ALTER COLUMN report_id SET NOT NULL;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0054_hiring_external_ref'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.AlterField(model_name='reportschedule', name='report',
                                      field=models.ForeignKey(blank=True, null=True, on_delete=models.DO_NOTHING,
                                                              related_name='schedules', to='hajiri.savedreport')),
                migrations.AddField(model_name='reportschedule', name='builtin',
                                    field=models.TextField(blank=True, null=True)),
            ],
        ),
    ]
