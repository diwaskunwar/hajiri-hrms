"""
Industrial baseline, pay:

* salary_assignment gains wage_basis ('monthly', 'daily' or 'hourly') and wage_rate (the rate per day or per hour).
  A daily or hourly assignment pays BASIC as the rate times the days or hours paid in the period; overtime and leave
  pay use the same rate (hajiri/payroll/runs.py, engines/payroll/compute.py). The database requires a rate exactly
  when the basis is daily or hourly. salary_assignment_history keeps both columns of the versions it records.
* allowance_rule: the company's shift and night allowances, as data. A shift rule pays an amount (or a share of the
  day's wage) for each day worked on one of its shifts; a night rule pays an amount (or a share of the hourly wage)
  per hour worked inside the attendance policy's night window. Rules are dated, may be limited to worker categories,
  and say which payslip line they are paid as. No amount or rate is shipped: every rule is the company's own.

Add-only: existing assignments are 'monthly' with no rate and pay exactly as before; there are no rules until a
company adds them. Reversible.
"""
import django.contrib.postgres.fields
import django.contrib.postgres.fields.ranges
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
ALTER TABLE public.salary_assignment
    ADD COLUMN wage_basis text DEFAULT 'monthly'::text NOT NULL,
    ADD COLUMN wage_rate numeric(12,2);
ALTER TABLE public.salary_assignment
    ADD CONSTRAINT salary_assignment_wage_basis_check
        CHECK ((wage_basis = ANY (ARRAY['monthly'::text, 'daily'::text, 'hourly'::text]))),
    ADD CONSTRAINT salary_assignment_wage_rate_check
        CHECK ((((wage_basis = 'monthly'::text) = (wage_rate IS NULL)) AND ((wage_rate IS NULL) OR (wage_rate > (0)::numeric))));
ALTER TABLE public.salary_assignment_history
    ADD COLUMN wage_basis text DEFAULT 'monthly'::text NOT NULL,
    ADD COLUMN wage_rate numeric(12,2);

CREATE TABLE public.allowance_rule (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    kind text NOT NULL,
    shift_ids uuid[] DEFAULT '{}'::uuid[] NOT NULL,
    category_ids uuid[] DEFAULT '{}'::uuid[] NOT NULL,
    amount numeric(12,2),
    rate numeric(8,4),
    taxable boolean DEFAULT true NOT NULL,
    valid daterange NOT NULL,
    note text,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT allowance_rule_pkey PRIMARY KEY (id),
    CONSTRAINT allowance_rule_kind_check CHECK ((kind = ANY (ARRAY['shift'::text, 'night'::text]))),
    CONSTRAINT allowance_rule_code_check CHECK ((code ~ '^[A-Z][A-Z0-9_]{1,23}$'::text)),
    CONSTRAINT allowance_rule_name_check CHECK ((length(btrim(name)) >= 1)),
    CONSTRAINT allowance_rule_value_check CHECK (((num_nonnulls(amount, rate) = 1) AND (COALESCE(amount, rate) > (0)::numeric))),
    CONSTRAINT allowance_rule_shifts_check CHECK (((kind = 'night'::text) OR (cardinality(shift_ids) > 0))),
    CONSTRAINT allowance_rule_valid_check CHECK (((NOT isempty(valid)) AND (lower(valid) IS NOT NULL))),
    CONSTRAINT allowance_rule_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT allowance_rule_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id)
);
CREATE INDEX allowance_rule_company_idx ON public.allowance_rule USING btree (company_id);
"""

REVERSE = """
DROP TABLE public.allowance_rule;
ALTER TABLE public.salary_assignment_history DROP COLUMN wage_rate, DROP COLUMN wage_basis;
ALTER TABLE public.salary_assignment DROP COLUMN wage_rate, DROP COLUMN wage_basis;
"""

BASIS = [('monthly', 'Monthly salary'), ('daily', 'Daily wage'), ('hourly', 'Hourly wage')]


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0027_shop_floor_access'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.AddField(
                    model_name='salaryassignment',
                    name='wage_basis',
                    field=models.TextField(choices=BASIS, db_default='monthly'),
                ),
                migrations.AddField(
                    model_name='salaryassignment',
                    name='wage_rate',
                    field=models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True),
                ),
                migrations.AddField(
                    model_name='salaryassignmenthistory',
                    name='wage_basis',
                    field=models.TextField(choices=BASIS, db_default='monthly'),
                ),
                migrations.AddField(
                    model_name='salaryassignmenthistory',
                    name='wage_rate',
                    field=models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True),
                ),
                migrations.CreateModel(
                    name='AllowanceRule',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('code', models.TextField()),
                        ('name', models.TextField()),
                        ('kind', models.TextField(choices=[('shift', 'Shift allowance'), ('night', 'Night allowance')])),
                        ('shift_ids', django.contrib.postgres.fields.ArrayField(base_field=models.UUIDField(), db_default=[], size=None)),
                        ('category_ids', django.contrib.postgres.fields.ArrayField(base_field=models.UUIDField(), db_default=[], size=None)),
                        ('amount', models.DecimalField(blank=True, decimal_places=2, max_digits=12, null=True)),
                        ('rate', models.DecimalField(blank=True, decimal_places=4, max_digits=8, null=True)),
                        ('taxable', models.BooleanField(db_default=True)),
                        ('valid', django.contrib.postgres.fields.ranges.DateRangeField()),
                        ('note', models.TextField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='allowance_rules', to='hajiri.company')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                    ],
                    options={'db_table': 'allowance_rule'},
                ),
            ],
        ),
    ]
