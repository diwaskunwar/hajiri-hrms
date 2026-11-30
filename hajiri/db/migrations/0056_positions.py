"""
Position management (hajiri/jobs/positions.py).

* position: a seat in the organisation, existing whether or not someone holds it: code, title, job title
  (designation), department, branch, cost centre, the position it reports to, FTE (0.01 to 1), monthly budget,
  status (active, frozen, closed) and its holder. One person holds at most one position.
* headcount_plan: planned headcount and monthly cost per department per Nepali fiscal year.
* hiring_requisition gains position_id: the vacant position a hiring request fills.

Add-only. Reversible.
"""
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
CREATE TABLE public.position (
    id uuid DEFAULT uuidv7() NOT NULL PRIMARY KEY,
    company_id uuid NOT NULL REFERENCES public.company(id),
    code text NOT NULL,
    title text NOT NULL,
    designation_id uuid REFERENCES public.designation(id),
    org_unit_id uuid REFERENCES public.org_unit(id),
    branch_id uuid REFERENCES public.branch(id),
    cost_centre_id uuid REFERENCES public.cost_centre(id),
    reports_to_id uuid REFERENCES public.position(id),
    fte numeric(3,2) DEFAULT 1 NOT NULL,
    budget_monthly numeric(12,2),
    status text DEFAULT 'active' NOT NULL,
    holder_id uuid REFERENCES public.employee(id),
    filled_since date,
    note text,
    created_by uuid REFERENCES public.app_user(id),
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT position_code_check CHECK ((char_length(code) >= 1) AND (char_length(code) <= 40)),
    CONSTRAINT position_title_check CHECK ((char_length(title) >= 1) AND (char_length(title) <= 120)),
    CONSTRAINT position_fte_check CHECK ((fte > 0) AND (fte <= 1)),
    CONSTRAINT position_budget_check CHECK ((budget_monthly IS NULL) OR (budget_monthly >= 0)),
    CONSTRAINT position_status_check CHECK (status = ANY (ARRAY['active'::text, 'frozen'::text, 'closed'::text])),
    CONSTRAINT position_note_check CHECK ((note IS NULL) OR (char_length(note) <= 1000)),
    CONSTRAINT position_not_own_manager CHECK ((reports_to_id IS NULL) OR (reports_to_id <> id)),
    CONSTRAINT position_closed_empty CHECK ((status <> 'closed'::text) OR (holder_id IS NULL)),
    CONSTRAINT position_company_id_code_key UNIQUE (company_id, code)
);
CREATE UNIQUE INDEX position_holder_key ON public.position (holder_id) WHERE (holder_id IS NOT NULL);
CREATE INDEX position_company_unit_idx ON public.position (company_id, org_unit_id);
CREATE INDEX position_reports_to_idx ON public.position (reports_to_id);

CREATE TABLE public.headcount_plan (
    id uuid DEFAULT uuidv7() NOT NULL PRIMARY KEY,
    company_id uuid NOT NULL REFERENCES public.company(id),
    org_unit_id uuid NOT NULL REFERENCES public.org_unit(id),
    fiscal_year smallint NOT NULL,
    planned_headcount integer NOT NULL,
    planned_monthly_cost numeric(14,2),
    note text,
    updated_by uuid REFERENCES public.app_user(id),
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT headcount_plan_year_check CHECK ((fiscal_year >= 2000) AND (fiscal_year <= 2200)),
    CONSTRAINT headcount_plan_headcount_check CHECK ((planned_headcount >= 0) AND (planned_headcount <= 100000)),
    CONSTRAINT headcount_plan_cost_check CHECK ((planned_monthly_cost IS NULL) OR (planned_monthly_cost >= 0)),
    CONSTRAINT headcount_plan_note_check CHECK ((note IS NULL) OR (char_length(note) <= 500)),
    CONSTRAINT headcount_plan_company_id_org_unit_id_fiscal_year_key UNIQUE (company_id, org_unit_id, fiscal_year)
);

ALTER TABLE public.hiring_requisition ADD COLUMN position_id uuid REFERENCES public.position(id);
CREATE INDEX hiring_requisition_position_idx ON public.hiring_requisition (position_id) WHERE (position_id IS NOT NULL);
"""

REVERSE = """
DROP INDEX public.hiring_requisition_position_idx;
ALTER TABLE public.hiring_requisition DROP COLUMN position_id;
DROP TABLE public.headcount_plan;
DROP TABLE public.position;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0055_report_schedule_builtin'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.CreateModel(
                    name='Position',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('code', models.TextField()),
                        ('title', models.TextField()),
                        ('fte', models.DecimalField(db_default=1, decimal_places=2, max_digits=3)),
                        ('budget_monthly', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                        ('status', models.TextField(choices=[('active', 'Active'), ('frozen', 'Frozen'), ('closed', 'Closed')], db_default='active')),
                        ('filled_since', models.DateField(blank=True, null=True)),
                        ('note', models.TextField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('branch', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='positions', to='hajiri.branch')),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='positions', to='hajiri.company')),
                        ('cost_centre', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='positions', to='hajiri.costcentre')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                        ('designation', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='positions', to='hajiri.designation')),
                        ('holder', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='positions', to='hajiri.employee')),
                        ('org_unit', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='positions', to='hajiri.orgunit')),
                        ('reports_to', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='direct_positions', to='hajiri.position')),
                    ],
                    options={
                        'db_table': 'position',
                        'unique_together': {('company', 'code')},
                    },
                ),
                migrations.AddField(
                    model_name='hiringrequisition',
                    name='position',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='requisitions', to='hajiri.position'),
                ),
                migrations.CreateModel(
                    name='HeadcountPlan',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('fiscal_year', models.SmallIntegerField()),
                        ('planned_headcount', models.IntegerField()),
                        ('planned_monthly_cost', models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                        ('note', models.TextField(blank=True, null=True)),
                        ('updated_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='headcount_plans', to='hajiri.company')),
                        ('org_unit', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='headcount_plans', to='hajiri.orgunit')),
                        ('updated_by', models.ForeignKey(blank=True, db_column='updated_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'headcount_plan',
                        'unique_together': {('company', 'org_unit', 'fiscal_year')},
                    },
                ),
            ],
        ),
    ]
