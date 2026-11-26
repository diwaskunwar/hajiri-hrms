"""
Industrial baseline, who works here:

* worker_category: a company-defined list (permanent, temporary, casual, trainee, apprentice, substitute...). Each
  category says whether its people are paid through payroll, overrides overtime eligibility or not, and may limit the
  leave types that apply. All of it is the company's configuration.
* contractor: labour suppliers (code, name, PAN, licence number and validity, contacts). `payroll_included` is false
  by default: their workers are not paid through the company's payroll.
* employee_assignment gains worker_category_id, engagement_type ('direct' or 'contract_labour') and contractor_id,
  dated with the rest of the assignment. The database requires a contractor exactly when the engagement is
  contract_labour.

Add-only: existing assignments have no category, engagement_type 'direct' (what every existing employee is) and no
contractor, so they work as before. Reversible.
"""
import django.contrib.postgres.fields
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
CREATE TABLE public.worker_category (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    code text NOT NULL,
    name_en text NOT NULL,
    name_ne text,
    description text,
    payroll_eligible boolean DEFAULT true NOT NULL,
    ot_eligible boolean,
    leave_codes text[],
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT worker_category_pkey PRIMARY KEY (id),
    CONSTRAINT worker_category_company_id_code_key UNIQUE (company_id, code),
    CONSTRAINT worker_category_code_check CHECK ((length(btrim(code)) BETWEEN 1 AND 20)),
    CONSTRAINT worker_category_name_check CHECK ((length(btrim(name_en)) >= 1)),
    CONSTRAINT worker_category_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id)
);

CREATE TABLE public.contractor (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    pan text,
    licence_no text,
    licence_valid_from date,
    licence_valid_to date,
    contact_name text,
    phone text,
    email text,
    address text,
    payroll_included boolean DEFAULT false NOT NULL,
    status text DEFAULT 'active'::text NOT NULL,
    note text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT contractor_pkey PRIMARY KEY (id),
    CONSTRAINT contractor_company_id_code_key UNIQUE (company_id, code),
    CONSTRAINT contractor_code_check CHECK ((length(btrim(code)) BETWEEN 1 AND 20)),
    CONSTRAINT contractor_name_check CHECK ((length(btrim(name)) >= 1)),
    CONSTRAINT contractor_status_check CHECK ((status = ANY (ARRAY['active'::text, 'inactive'::text]))),
    CONSTRAINT contractor_licence_dates_check CHECK (((licence_valid_from IS NULL) OR (licence_valid_to IS NULL)
        OR (licence_valid_to >= licence_valid_from))),
    CONSTRAINT contractor_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id)
);

ALTER TABLE public.employee_assignment
    ADD COLUMN worker_category_id uuid,
    ADD COLUMN engagement_type text DEFAULT 'direct'::text NOT NULL,
    ADD COLUMN contractor_id uuid;
ALTER TABLE public.employee_assignment
    ADD CONSTRAINT employee_assignment_worker_category_id_fkey FOREIGN KEY (worker_category_id)
        REFERENCES public.worker_category(id),
    ADD CONSTRAINT employee_assignment_contractor_id_fkey FOREIGN KEY (contractor_id) REFERENCES public.contractor(id),
    ADD CONSTRAINT employee_assignment_engagement_type_check
        CHECK ((engagement_type = ANY (ARRAY['direct'::text, 'contract_labour'::text]))),
    ADD CONSTRAINT employee_assignment_contractor_check
        CHECK (((engagement_type = 'contract_labour'::text) = (contractor_id IS NOT NULL)));
CREATE INDEX employee_assignment_worker_category_idx ON public.employee_assignment USING btree (worker_category_id)
    WHERE (worker_category_id IS NOT NULL);
CREATE INDEX employee_assignment_contractor_idx ON public.employee_assignment USING btree (contractor_id)
    WHERE (contractor_id IS NOT NULL);
"""

REVERSE = """
ALTER TABLE public.employee_assignment DROP COLUMN contractor_id, DROP COLUMN engagement_type, DROP COLUMN worker_category_id;
DROP TABLE public.contractor;
DROP TABLE public.worker_category;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0023_industrial_organisation'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.CreateModel(
                    name='WorkerCategory',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('code', models.TextField()),
                        ('name_en', models.TextField()),
                        ('name_ne', models.TextField(blank=True, null=True)),
                        ('description', models.TextField(blank=True, null=True)),
                        ('payroll_eligible', models.BooleanField(db_default=True)),
                        ('ot_eligible', models.BooleanField(blank=True, null=True)),
                        ('leave_codes', django.contrib.postgres.fields.ArrayField(base_field=models.TextField(), blank=True, null=True, size=None)),
                        ('active', models.BooleanField(db_default=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='worker_categories', to='hajiri.company')),
                    ],
                    options={'db_table': 'worker_category', 'unique_together': {('company', 'code')}},
                ),
                migrations.CreateModel(
                    name='Contractor',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('code', models.TextField()),
                        ('name', models.TextField()),
                        ('pan', models.TextField(blank=True, null=True)),
                        ('licence_no', models.TextField(blank=True, null=True)),
                        ('licence_valid_from', models.DateField(blank=True, null=True)),
                        ('licence_valid_to', models.DateField(blank=True, null=True)),
                        ('contact_name', models.TextField(blank=True, null=True)),
                        ('phone', models.TextField(blank=True, null=True)),
                        ('email', models.TextField(blank=True, null=True)),
                        ('address', models.TextField(blank=True, null=True)),
                        ('payroll_included', models.BooleanField(db_default=False)),
                        ('status', models.TextField(choices=[('active', 'Active'), ('inactive', 'Inactive')], db_default='active')),
                        ('note', models.TextField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='contractors', to='hajiri.company')),
                    ],
                    options={'db_table': 'contractor', 'unique_together': {('company', 'code')}},
                ),
                migrations.AddField(
                    model_name='employeeassignment',
                    name='worker_category',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='employee_assignments', to='hajiri.workercategory'),
                ),
                migrations.AddField(
                    model_name='employeeassignment',
                    name='engagement_type',
                    field=models.TextField(choices=[('direct', 'Direct'), ('contract_labour', 'Contract labour')], db_default='direct'),
                ),
                migrations.AddField(
                    model_name='employeeassignment',
                    name='contractor',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='employee_assignments', to='hajiri.contractor'),
                ),
            ],
        ),
    ]
