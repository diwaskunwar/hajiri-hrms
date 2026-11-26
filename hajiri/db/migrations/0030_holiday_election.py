"""
Optional holidays apply per employee (B10).

holiday_election: an employee's choice to take an optional holiday, by holiday or by observance code (which carries
over to later years). Before this, optional holidays were never applied to anyone (attendance/repo.py filtered
optional=False). The database allows one active election per employee and holiday (or observance), and every row
names exactly one of the two. Withdrawn elections stay (withdrawn_at); an election goes with its holiday if the
holiday row itself is ever deleted.

No data changes: no election exists yet, so no attendance day changes until someone elects a holiday.
"""
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
CREATE TABLE public.holiday_election (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    employee_id uuid NOT NULL,
    holiday_id uuid,
    observance text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by uuid,
    withdrawn_at timestamp with time zone,
    withdrawn_by uuid,
    CONSTRAINT holiday_election_pkey PRIMARY KEY (id),
    CONSTRAINT holiday_election_target CHECK (((holiday_id IS NULL) <> (observance IS NULL))),
    CONSTRAINT holiday_election_observance_check CHECK (((observance IS NULL) OR (observance ~ '^[a-z0-9_:-]{1,60}$'::text))),
    CONSTRAINT holiday_election_withdrawn CHECK (((withdrawn_at IS NOT NULL) OR (withdrawn_by IS NULL))),
    CONSTRAINT holiday_election_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT holiday_election_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES public.employee(id),
    CONSTRAINT holiday_election_holiday_id_fkey FOREIGN KEY (holiday_id) REFERENCES public.holiday(id) ON DELETE CASCADE,
    CONSTRAINT holiday_election_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id),
    CONSTRAINT holiday_election_withdrawn_by_fkey FOREIGN KEY (withdrawn_by) REFERENCES public.app_user(id)
);
CREATE UNIQUE INDEX holiday_election_active_holiday ON public.holiday_election USING btree (employee_id, holiday_id)
    WHERE ((withdrawn_at IS NULL) AND (holiday_id IS NOT NULL));
CREATE UNIQUE INDEX holiday_election_active_observance ON public.holiday_election USING btree (employee_id, observance)
    WHERE ((withdrawn_at IS NULL) AND (observance IS NOT NULL));
CREATE INDEX holiday_election_holiday_idx ON public.holiday_election USING btree (holiday_id);
"""

REVERSE = """
DROP TABLE public.holiday_election;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0029_password_reset'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.CreateModel(
                    name='HolidayElection',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('observance', models.TextField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('withdrawn_at', models.DateTimeField(blank=True, null=True)),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='holiday_elections', to='hajiri.company')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='holiday_elections_as_created_by', to='hajiri.appuser')),
                        ('employee', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='holiday_elections', to='hajiri.employee')),
                        ('holiday', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='holiday_elections', to='hajiri.holiday')),
                        ('withdrawn_by', models.ForeignKey(blank=True, db_column='withdrawn_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='holiday_elections_as_withdrawn_by', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'holiday_election',
                    },
                ),
            ],
        ),
    ]
