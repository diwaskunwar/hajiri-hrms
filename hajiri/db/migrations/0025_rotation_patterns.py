"""
Industrial baseline, rotations:

* shift_pattern + shift_pattern_day: a cycle of N days (1 to 56), each a shift or off.
* crew: people who work a pattern together; on anchor_date the crew is on day 0 of the cycle. Crews of a 3- or 4-crew
  continuous operation share a pattern with anchors some days apart.
* crew_member: who is in which crew when (one crew per person at a time, WITHOUT OVERLAPS key).
* roster.source: 'manual' (set by hand, the default and what every existing row is) or 'pattern' (written by applying
  a rotation). Re-applying a rotation rewrites only 'pattern' rows, so hand edits stay.

Nothing is generated automatically: HR applies a crew's pattern to a date range and the existing roster and the
roster-driven weekly off do the rest (an off day of the pattern is an "Off" roster cell, which is the weekly off).
Add-only and reversible.
"""
import django.contrib.postgres.fields.ranges
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
CREATE TABLE public.shift_pattern (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    description text,
    cycle_days smallint NOT NULL,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT shift_pattern_pkey PRIMARY KEY (id),
    CONSTRAINT shift_pattern_company_id_code_key UNIQUE (company_id, code),
    CONSTRAINT shift_pattern_cycle_days_check CHECK (((cycle_days >= 1) AND (cycle_days <= 56))),
    CONSTRAINT shift_pattern_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id)
);

CREATE TABLE public.shift_pattern_day (
    pattern_id uuid NOT NULL,
    day_index smallint NOT NULL,
    shift_id uuid,
    CONSTRAINT shift_pattern_day_pkey PRIMARY KEY (pattern_id, day_index),
    CONSTRAINT shift_pattern_day_index_check CHECK (((day_index >= 0) AND (day_index < 56))),
    CONSTRAINT shift_pattern_day_pattern_id_fkey FOREIGN KEY (pattern_id) REFERENCES public.shift_pattern(id)
        ON DELETE CASCADE,
    CONSTRAINT shift_pattern_day_shift_id_fkey FOREIGN KEY (shift_id) REFERENCES public.shift(id)
);
CREATE INDEX shift_pattern_day_shift_idx ON public.shift_pattern_day USING btree (shift_id) WHERE (shift_id IS NOT NULL);

CREATE TABLE public.crew (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    pattern_id uuid NOT NULL,
    anchor_date date NOT NULL,
    branch_id uuid,
    org_unit_id uuid,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT crew_pkey PRIMARY KEY (id),
    CONSTRAINT crew_company_id_code_key UNIQUE (company_id, code),
    CONSTRAINT crew_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT crew_pattern_id_fkey FOREIGN KEY (pattern_id) REFERENCES public.shift_pattern(id),
    CONSTRAINT crew_branch_id_fkey FOREIGN KEY (branch_id) REFERENCES public.branch(id),
    CONSTRAINT crew_org_unit_id_fkey FOREIGN KEY (org_unit_id) REFERENCES public.org_unit(id)
);

CREATE TABLE public.crew_member (
    employee_id uuid NOT NULL,
    valid daterange NOT NULL,
    crew_id uuid NOT NULL,
    CONSTRAINT crew_member_pkey PRIMARY KEY (employee_id, valid WITHOUT OVERLAPS),
    CONSTRAINT crew_member_valid_check CHECK ((NOT isempty(valid))),
    CONSTRAINT crew_member_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES public.employee(id),
    CONSTRAINT crew_member_crew_id_fkey FOREIGN KEY (crew_id) REFERENCES public.crew(id)
);
CREATE INDEX crew_member_crew_idx ON public.crew_member USING btree (crew_id);

ALTER TABLE public.roster ADD COLUMN source text DEFAULT 'manual'::text NOT NULL;
ALTER TABLE public.roster ADD CONSTRAINT roster_source_check CHECK ((source = ANY (ARRAY['manual'::text, 'pattern'::text])));
"""

REVERSE = """
ALTER TABLE public.roster DROP COLUMN source;
DROP TABLE public.crew_member;
DROP TABLE public.crew;
DROP TABLE public.shift_pattern_day;
DROP TABLE public.shift_pattern;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0024_worker_category_contractor'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.CreateModel(
                    name='ShiftPattern',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('code', models.TextField()),
                        ('name', models.TextField()),
                        ('description', models.TextField(blank=True, null=True)),
                        ('cycle_days', models.SmallIntegerField()),
                        ('active', models.BooleanField(db_default=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='shift_patterns', to='hajiri.company')),
                    ],
                    options={'db_table': 'shift_pattern', 'unique_together': {('company', 'code')}},
                ),
                migrations.CreateModel(
                    name='ShiftPatternDay',
                    fields=[
                        ('pk', models.CompositePrimaryKey('pattern_id', 'day_index', blank=True, editable=False, primary_key=True, serialize=False)),
                        ('day_index', models.SmallIntegerField()),
                        ('pattern', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='days', to='hajiri.shiftpattern')),
                        ('shift', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='pattern_days', to='hajiri.shift')),
                    ],
                    options={'db_table': 'shift_pattern_day'},
                ),
                migrations.CreateModel(
                    name='Crew',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('code', models.TextField()),
                        ('name', models.TextField()),
                        ('anchor_date', models.DateField()),
                        ('active', models.BooleanField(db_default=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='crews', to='hajiri.company')),
                        ('pattern', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='crews', to='hajiri.shiftpattern')),
                        ('branch', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='crews', to='hajiri.branch')),
                        ('org_unit', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='crews', to='hajiri.orgunit')),
                    ],
                    options={'db_table': 'crew', 'unique_together': {('company', 'code')}},
                ),
                migrations.CreateModel(
                    name='CrewMember',
                    fields=[
                        ('pk', models.CompositePrimaryKey('employee_id', 'valid', blank=True, editable=False, primary_key=True, serialize=False)),
                        ('valid', django.contrib.postgres.fields.ranges.DateRangeField()),
                        ('employee', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='crew_memberships', to='hajiri.employee')),
                        ('crew', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='members', to='hajiri.crew')),
                    ],
                    options={'db_table': 'crew_member'},
                ),
                migrations.AddField(
                    model_name='roster',
                    name='source',
                    field=models.TextField(choices=[('manual', 'Set by hand'), ('pattern', 'From a rotation pattern')], db_default='manual'),
                ),
            ],
        ),
    ]
