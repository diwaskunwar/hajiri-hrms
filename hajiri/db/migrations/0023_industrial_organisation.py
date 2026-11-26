"""
Industrial baseline, organisation:

* org_unit.kind may also be 'section', 'line' (a production line) or 'cell'. The tree, heads and dated assignments
  already exist, so a plant is a branch and its sections, lines and cells are org units under it.
* cost_centre: a company's cost centres (code, names, optional parent, active).
* org_unit.cost_centre_id: the default cost centre of the people in a unit.
* employee_assignment.cost_centre_id: a cost centre on the dated assignment, which wins over the unit's.

Add-only: every existing row keeps its values and has no cost centre (NULL). Reversible: going back drops the columns
and the table and restores the old kind list (NOT VALID, so rows of the new kinds do not block it).
"""
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

KINDS = "'department'::text, 'team'::text"

FORWARD = f"""
CREATE TABLE public.cost_centre (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    code text NOT NULL,
    name_en text NOT NULL,
    name_ne text,
    parent_id uuid,
    active boolean DEFAULT true NOT NULL,
    note text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT cost_centre_pkey PRIMARY KEY (id),
    CONSTRAINT cost_centre_company_id_code_key UNIQUE (company_id, code),
    CONSTRAINT cost_centre_code_check CHECK ((length(btrim(code)) BETWEEN 1 AND 20)),
    CONSTRAINT cost_centre_name_check CHECK ((length(btrim(name_en)) >= 1)),
    CONSTRAINT cost_centre_not_own_parent CHECK ((parent_id IS DISTINCT FROM id)),
    CONSTRAINT cost_centre_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT cost_centre_parent_id_fkey FOREIGN KEY (parent_id) REFERENCES public.cost_centre(id)
);

ALTER TABLE public.org_unit ADD COLUMN cost_centre_id uuid;
ALTER TABLE public.org_unit ADD CONSTRAINT org_unit_cost_centre_id_fkey FOREIGN KEY (cost_centre_id)
    REFERENCES public.cost_centre(id);
CREATE INDEX org_unit_cost_centre_idx ON public.org_unit USING btree (cost_centre_id) WHERE (cost_centre_id IS NOT NULL);

ALTER TABLE public.employee_assignment ADD COLUMN cost_centre_id uuid;
ALTER TABLE public.employee_assignment ADD CONSTRAINT employee_assignment_cost_centre_id_fkey FOREIGN KEY (cost_centre_id)
    REFERENCES public.cost_centre(id);
CREATE INDEX employee_assignment_cost_centre_idx ON public.employee_assignment USING btree (cost_centre_id)
    WHERE (cost_centre_id IS NOT NULL);

ALTER TABLE public.org_unit DROP CONSTRAINT IF EXISTS org_unit_kind_check;
ALTER TABLE public.org_unit ADD CONSTRAINT org_unit_kind_check
    CHECK ((kind = ANY (ARRAY[{KINDS}, 'section'::text, 'line'::text, 'cell'::text])));
"""

REVERSE = f"""
ALTER TABLE public.org_unit DROP CONSTRAINT IF EXISTS org_unit_kind_check;
ALTER TABLE public.org_unit ADD CONSTRAINT org_unit_kind_check CHECK ((kind = ANY (ARRAY[{KINDS}]))) NOT VALID;
ALTER TABLE public.employee_assignment DROP COLUMN cost_centre_id;
ALTER TABLE public.org_unit DROP COLUMN cost_centre_id;
DROP TABLE public.cost_centre;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0022_labour_rules_proposed'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.CreateModel(
                    name='CostCentre',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('code', models.TextField()),
                        ('name_en', models.TextField()),
                        ('name_ne', models.TextField(blank=True, null=True)),
                        ('active', models.BooleanField(db_default=True)),
                        ('note', models.TextField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='cost_centres', to='hajiri.company')),
                        ('parent', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='children', to='hajiri.costcentre')),
                    ],
                    options={'db_table': 'cost_centre', 'unique_together': {('company', 'code')}},
                ),
                migrations.AddField(
                    model_name='orgunit',
                    name='cost_centre',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='org_units', to='hajiri.costcentre'),
                ),
                migrations.AddField(
                    model_name='employeeassignment',
                    name='cost_centre',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='employee_assignments', to='hajiri.costcentre'),
                ),
                migrations.AlterField(
                    model_name='orgunit',
                    name='kind',
                    field=models.TextField(choices=[('department', 'Department'), ('team', 'Team'), ('section', 'Section'), ('line', 'Production line'), ('cell', 'Cell')]),
                ),
            ],
        ),
    ]
