"""
Job architecture (hajiri/jobs).

* job_family, job_grade: job families and grades, each grade with an optional monthly basic pay band (min, mid, max).
* designation gains grade_id and family_id; each company's free-text designation grades become grades (no band yet).
* job_description: versioned job descriptions per designation (one draft, one published at a time); jd_acknowledgement
  records who confirmed reading a published version.
* hiring_job gains jd_id: the job description a posting was made from.
* merit_cycle, merit_proposal: increment rounds with their per-person proposals; four-eyes approval checked by the
  database.

Add-only (plus the grade back-fill). Reversible.
"""
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
CREATE TABLE public.job_family (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    code text NOT NULL,
    name_en text NOT NULL,
    description text,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT job_family_pkey PRIMARY KEY (id),
    CONSTRAINT job_family_company_code_key UNIQUE (company_id, code),
    CONSTRAINT job_family_code_check CHECK (((length(code) >= 1) AND (length(code) <= 20))),
    CONSTRAINT job_family_name_check CHECK (((length(name_en) >= 1) AND (length(name_en) <= 120))),
    CONSTRAINT job_family_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id)
);

CREATE TABLE public.job_grade (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    code text NOT NULL,
    name_en text NOT NULL,
    rank smallint,
    pay_min numeric(14,2),
    pay_mid numeric(14,2),
    pay_max numeric(14,2),
    note text,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT job_grade_pkey PRIMARY KEY (id),
    CONSTRAINT job_grade_company_code_key UNIQUE (company_id, code),
    CONSTRAINT job_grade_code_check CHECK (((length(code) >= 1) AND (length(code) <= 40))),
    CONSTRAINT job_grade_name_check CHECK (((length(name_en) >= 1) AND (length(name_en) <= 120))),
    -- A band is all three figures or none, in order.
    CONSTRAINT job_grade_band_check CHECK ((((pay_min IS NULL) AND (pay_mid IS NULL) AND (pay_max IS NULL)) OR
        ((pay_min IS NOT NULL) AND (pay_mid IS NOT NULL) AND (pay_max IS NOT NULL) AND (pay_min > (0)::numeric)
         AND (pay_min <= pay_mid) AND (pay_mid <= pay_max)))),
    CONSTRAINT job_grade_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id)
);

ALTER TABLE public.designation
    ADD COLUMN grade_id uuid,
    ADD COLUMN family_id uuid;
ALTER TABLE public.designation
    ADD CONSTRAINT designation_grade_id_fkey FOREIGN KEY (grade_id) REFERENCES public.job_grade(id) ON DELETE SET NULL,
    ADD CONSTRAINT designation_family_id_fkey FOREIGN KEY (family_id) REFERENCES public.job_family(id) ON DELETE SET NULL;

-- Each company's free-text grades become grades (no pay band yet), linked from the designations that carry them.
INSERT INTO public.job_grade (company_id, code, name_en)
SELECT DISTINCT company_id, left(btrim(grade), 40), left(btrim(grade), 120) FROM public.designation
 WHERE grade IS NOT NULL AND btrim(grade) <> ''
ON CONFLICT DO NOTHING;
UPDATE public.designation d SET grade_id = g.id
  FROM public.job_grade g
 WHERE g.company_id = d.company_id AND g.code = left(btrim(d.grade), 40);

CREATE TABLE public.job_description (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    designation_id uuid NOT NULL,
    version integer NOT NULL,
    title text NOT NULL,
    summary text DEFAULT ''::text NOT NULL,
    responsibilities jsonb DEFAULT '[]'::jsonb NOT NULL,
    requirements jsonb DEFAULT '[]'::jsonb NOT NULL,
    kpis jsonb DEFAULT '[]'::jsonb NOT NULL,
    status text DEFAULT 'draft'::text NOT NULL,
    requires_ack boolean DEFAULT true NOT NULL,
    published_at timestamp with time zone,
    published_by uuid,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT job_description_pkey PRIMARY KEY (id),
    CONSTRAINT job_description_designation_version_key UNIQUE (designation_id, version),
    CONSTRAINT job_description_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'published'::text, 'retired'::text]))),
    CONSTRAINT job_description_published_check CHECK (((status = 'draft'::text) = (published_at IS NULL))),
    CONSTRAINT job_description_version_check CHECK ((version >= 1)),
    CONSTRAINT job_description_title_check CHECK (((length(title) >= 1) AND (length(title) <= 160))),
    CONSTRAINT job_description_lists_check CHECK (((jsonb_typeof(responsibilities) = 'array'::text) AND
        (jsonb_typeof(requirements) = 'array'::text) AND (jsonb_typeof(kpis) = 'array'::text))),
    CONSTRAINT job_description_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT job_description_designation_id_fkey FOREIGN KEY (designation_id) REFERENCES public.designation(id) ON DELETE CASCADE,
    CONSTRAINT job_description_published_by_fkey FOREIGN KEY (published_by) REFERENCES public.app_user(id),
    CONSTRAINT job_description_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id)
);
-- One version in force per designation, and at most one draft.
CREATE UNIQUE INDEX job_description_published_key ON public.job_description USING btree (designation_id) WHERE (status = 'published'::text);
CREATE UNIQUE INDEX job_description_draft_key ON public.job_description USING btree (designation_id) WHERE (status = 'draft'::text);
CREATE INDEX job_description_company_idx ON public.job_description USING btree (company_id, status);

CREATE TABLE public.jd_acknowledgement (
    id uuid DEFAULT uuidv7() NOT NULL,
    jd_id uuid NOT NULL,
    employee_id uuid NOT NULL,
    typed_name text NOT NULL,
    acknowledged_at timestamp with time zone DEFAULT now() NOT NULL,
    user_id uuid,
    CONSTRAINT jd_acknowledgement_pkey PRIMARY KEY (id),
    CONSTRAINT jd_acknowledgement_jd_employee_key UNIQUE (jd_id, employee_id),
    CONSTRAINT jd_acknowledgement_typed_name_check CHECK (((length(typed_name) >= 1) AND (length(typed_name) <= 120))),
    CONSTRAINT jd_acknowledgement_jd_id_fkey FOREIGN KEY (jd_id) REFERENCES public.job_description(id) ON DELETE CASCADE,
    CONSTRAINT jd_acknowledgement_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES public.employee(id) ON DELETE CASCADE,
    CONSTRAINT jd_acknowledgement_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.app_user(id)
);

ALTER TABLE public.hiring_job ADD COLUMN jd_id uuid;
ALTER TABLE public.hiring_job
    ADD CONSTRAINT hiring_job_jd_id_fkey FOREIGN KEY (jd_id) REFERENCES public.job_description(id) ON DELETE SET NULL;

CREATE TABLE public.merit_cycle (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    name text NOT NULL,
    perf_cycle_id uuid,
    effective_from date NOT NULL,
    budget_pct numeric(5,2) DEFAULT 0 NOT NULL,
    matrix jsonb NOT NULL,
    status text DEFAULT 'draft'::text NOT NULL,
    note text,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    submitted_by uuid,
    submitted_at timestamp with time zone,
    approved_by uuid,
    approved_at timestamp with time zone,
    applied_by uuid,
    applied_at timestamp with time zone,
    CONSTRAINT merit_cycle_pkey PRIMARY KEY (id),
    CONSTRAINT merit_cycle_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'submitted'::text, 'approved'::text, 'applied'::text, 'cancelled'::text]))),
    CONSTRAINT merit_cycle_name_check CHECK (((length(name) >= 1) AND (length(name) <= 120))),
    CONSTRAINT merit_cycle_budget_check CHECK (((budget_pct >= (0)::numeric) AND (budget_pct <= (100)::numeric))),
    CONSTRAINT merit_cycle_matrix_check CHECK ((jsonb_typeof(matrix) = 'object'::text)),
    -- The approver is never the person who submitted the proposals.
    CONSTRAINT merit_cycle_four_eyes_check CHECK (((approved_by IS NULL) OR (submitted_by IS NULL) OR (approved_by <> submitted_by))),
    CONSTRAINT merit_cycle_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT merit_cycle_perf_cycle_id_fkey FOREIGN KEY (perf_cycle_id) REFERENCES public.perf_cycle(id) ON DELETE SET NULL,
    CONSTRAINT merit_cycle_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id),
    CONSTRAINT merit_cycle_submitted_by_fkey FOREIGN KEY (submitted_by) REFERENCES public.app_user(id),
    CONSTRAINT merit_cycle_approved_by_fkey FOREIGN KEY (approved_by) REFERENCES public.app_user(id),
    CONSTRAINT merit_cycle_applied_by_fkey FOREIGN KEY (applied_by) REFERENCES public.app_user(id)
);

CREATE TABLE public.merit_proposal (
    id uuid DEFAULT uuidv7() NOT NULL,
    cycle_id uuid NOT NULL,
    employee_id uuid NOT NULL,
    basis text DEFAULT 'monthly'::text NOT NULL,
    rating numeric(4,2),
    grade_id uuid,
    current_amount numeric(14,2) NOT NULL,
    compa_ratio numeric(6,3),
    suggested_pct numeric(5,2) DEFAULT 0 NOT NULL,
    proposed_pct numeric(5,2) DEFAULT 0 NOT NULL,
    new_amount numeric(14,2) NOT NULL,
    note text,
    applied_at timestamp with time zone,
    CONSTRAINT merit_proposal_pkey PRIMARY KEY (id),
    CONSTRAINT merit_proposal_cycle_employee_key UNIQUE (cycle_id, employee_id),
    CONSTRAINT merit_proposal_basis_check CHECK ((basis = ANY (ARRAY['monthly'::text, 'daily'::text, 'hourly'::text]))),
    CONSTRAINT merit_proposal_pct_check CHECK (((proposed_pct >= (0)::numeric) AND (proposed_pct <= (100)::numeric))),
    CONSTRAINT merit_proposal_amount_check CHECK (((current_amount >= (0)::numeric) AND (new_amount >= current_amount))),
    CONSTRAINT merit_proposal_cycle_id_fkey FOREIGN KEY (cycle_id) REFERENCES public.merit_cycle(id) ON DELETE CASCADE,
    CONSTRAINT merit_proposal_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES public.employee(id) ON DELETE CASCADE,
    CONSTRAINT merit_proposal_grade_id_fkey FOREIGN KEY (grade_id) REFERENCES public.job_grade(id) ON DELETE SET NULL
);
CREATE INDEX merit_proposal_cycle_idx ON public.merit_proposal USING btree (cycle_id);
"""

REVERSE = """
DROP TABLE public.merit_proposal;
DROP TABLE public.merit_cycle;
ALTER TABLE public.hiring_job DROP CONSTRAINT hiring_job_jd_id_fkey;
ALTER TABLE public.hiring_job DROP COLUMN jd_id;
DROP TABLE public.jd_acknowledgement;
DROP TABLE public.job_description;
ALTER TABLE public.designation DROP CONSTRAINT designation_family_id_fkey, DROP CONSTRAINT designation_grade_id_fkey;
ALTER TABLE public.designation DROP COLUMN family_id, DROP COLUMN grade_id;
DROP TABLE public.job_grade;
DROP TABLE public.job_family;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0045_finance'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[

                migrations.CreateModel(
                    name='JobDescription',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('version', models.IntegerField()),
                        ('title', models.TextField()),
                        ('summary', models.TextField(db_default='')),
                        ('responsibilities', models.JSONField(db_default=models.Value([], output_field=models.JSONField()))),
                        ('requirements', models.JSONField(db_default=models.Value([], output_field=models.JSONField()))),
                        ('kpis', models.JSONField(db_default=models.Value([], output_field=models.JSONField()))),
                        ('status', models.TextField(choices=[('draft', 'Draft'), ('published', 'Published'), ('retired', 'Retired')], db_default='draft')),
                        ('requires_ack', models.BooleanField(db_default=True)),
                        ('published_at', models.DateTimeField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('updated_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='job_descriptions', to='hajiri.company')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                        ('designation', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='job_descriptions', to='hajiri.designation')),
                        ('published_by', models.ForeignKey(blank=True, db_column='published_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'job_description',
                        'unique_together': {('designation', 'version')},
                    },
                ),
                migrations.AddField(
                    model_name='hiringjob',
                    name='jd',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='hiring_jobs', to='hajiri.jobdescription'),
                ),
                migrations.CreateModel(
                    name='JobFamily',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('code', models.TextField()),
                        ('name_en', models.TextField()),
                        ('description', models.TextField(blank=True, null=True)),
                        ('active', models.BooleanField(db_default=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='job_families', to='hajiri.company')),
                    ],
                    options={
                        'db_table': 'job_family',
                        'unique_together': {('company', 'code')},
                    },
                ),
                migrations.AddField(
                    model_name='designation',
                    name='family',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='designations', to='hajiri.jobfamily'),
                ),
                migrations.CreateModel(
                    name='JobGrade',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('code', models.TextField()),
                        ('name_en', models.TextField()),
                        ('rank', models.SmallIntegerField(blank=True, null=True)),
                        ('pay_min', models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                        ('pay_mid', models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                        ('pay_max', models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                        ('note', models.TextField(blank=True, null=True)),
                        ('active', models.BooleanField(db_default=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='job_grades', to='hajiri.company')),
                    ],
                    options={
                        'db_table': 'job_grade',
                        'unique_together': {('company', 'code')},
                    },
                ),
                migrations.AddField(
                    model_name='designation',
                    name='grade_ref',
                    field=models.ForeignKey(blank=True, db_column='grade_id', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='designations', to='hajiri.jobgrade'),
                ),
                migrations.CreateModel(
                    name='MeritCycle',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('name', models.TextField()),
                        ('effective_from', models.DateField()),
                        ('budget_pct', models.DecimalField(db_default=0, decimal_places=2, max_digits=5)),
                        ('matrix', models.JSONField()),
                        ('status', models.TextField(choices=[('draft', 'Draft'), ('submitted', 'Submitted'), ('approved', 'Approved'), ('applied', 'Applied'), ('cancelled', 'Cancelled')], db_default='draft')),
                        ('note', models.TextField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('submitted_at', models.DateTimeField(blank=True, null=True)),
                        ('approved_at', models.DateTimeField(blank=True, null=True)),
                        ('applied_at', models.DateTimeField(blank=True, null=True)),
                        ('applied_by', models.ForeignKey(blank=True, db_column='applied_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                        ('approved_by', models.ForeignKey(blank=True, db_column='approved_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='merit_cycles', to='hajiri.company')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                        ('perf_cycle', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='merit_cycles', to='hajiri.perfcycle')),
                        ('submitted_by', models.ForeignKey(blank=True, db_column='submitted_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'merit_cycle',
                    },
                ),
                migrations.CreateModel(
                    name='JdAcknowledgement',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('typed_name', models.TextField()),
                        ('acknowledged_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('employee', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='jd_acknowledgements', to='hajiri.employee')),
                        ('user', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                        ('jd', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='acknowledgements', to='hajiri.jobdescription')),
                    ],
                    options={
                        'db_table': 'jd_acknowledgement',
                        'unique_together': {('jd', 'employee')},
                    },
                ),
                migrations.CreateModel(
                    name='MeritProposal',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('basis', models.TextField(db_default='monthly')),
                        ('rating', models.DecimalField(blank=True, decimal_places=2, max_digits=4, null=True)),
                        ('current_amount', models.DecimalField(decimal_places=2, max_digits=14)),
                        ('compa_ratio', models.DecimalField(blank=True, decimal_places=3, max_digits=6, null=True)),
                        ('suggested_pct', models.DecimalField(db_default=0, decimal_places=2, max_digits=5)),
                        ('proposed_pct', models.DecimalField(db_default=0, decimal_places=2, max_digits=5)),
                        ('new_amount', models.DecimalField(decimal_places=2, max_digits=14)),
                        ('note', models.TextField(blank=True, null=True)),
                        ('applied_at', models.DateTimeField(blank=True, null=True)),
                        ('cycle', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='proposals', to='hajiri.meritcycle')),
                        ('employee', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='merit_proposals', to='hajiri.employee')),
                        ('grade', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='merit_proposals', to='hajiri.jobgrade')),
                    ],
                    options={
                        'db_table': 'merit_proposal',
                        'unique_together': {('cycle', 'employee')},
                    },
                ),
            ],
        ),
    ]
