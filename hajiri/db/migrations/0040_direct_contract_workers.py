"""
Contract workers the company pays itself (engagement_type 'direct_contract'), and rates for a worker category of them
(a contract_rate with only a worker category).
"""
from django.db import migrations, models

FORWARD = r"""
ALTER TABLE public.employee_assignment DROP CONSTRAINT employee_assignment_engagement_type_check;
ALTER TABLE public.employee_assignment ADD CONSTRAINT employee_assignment_engagement_type_check
    CHECK ((engagement_type = ANY (ARRAY['direct'::text, 'contract_labour'::text, 'direct_contract'::text])));

-- A rate is for a contractor (optionally one of its worker categories), for one worker, or for a worker category of
-- the company's own contract workers.
ALTER TABLE public.contract_rate DROP CONSTRAINT contract_rate_target_check, DROP CONSTRAINT contract_rate_category_check;
ALTER TABLE public.contract_rate
    ADD CONSTRAINT contract_rate_target_check CHECK ((
        ((contractor_id IS NOT NULL)::integer + (employee_id IS NOT NULL)::integer) = 1
        OR (contractor_id IS NULL AND employee_id IS NULL AND worker_category_id IS NOT NULL))),
    ADD CONSTRAINT contract_rate_category_check CHECK (((worker_category_id IS NULL) OR (employee_id IS NULL)));
"""

REVERSE = r"""
DELETE FROM public.contract_rate WHERE contractor_id IS NULL AND employee_id IS NULL;
ALTER TABLE public.contract_rate DROP CONSTRAINT contract_rate_target_check, DROP CONSTRAINT contract_rate_category_check;
ALTER TABLE public.contract_rate
    ADD CONSTRAINT contract_rate_target_check CHECK (((contractor_id IS NOT NULL) <> (employee_id IS NOT NULL))),
    ADD CONSTRAINT contract_rate_category_check CHECK (((worker_category_id IS NULL) OR (contractor_id IS NOT NULL)));
UPDATE public.employee_assignment SET engagement_type = 'direct' WHERE engagement_type = 'direct_contract';
ALTER TABLE public.employee_assignment DROP CONSTRAINT employee_assignment_engagement_type_check;
ALTER TABLE public.employee_assignment ADD CONSTRAINT employee_assignment_engagement_type_check
    CHECK ((engagement_type = ANY (ARRAY['direct'::text, 'contract_labour'::text])));
"""


class Migration(migrations.Migration):
    dependencies = [('hajiri', '0039_contractor_payments')]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.AlterField(
                    model_name='employeeassignment',
                    name='engagement_type',
                    field=models.TextField(choices=[('direct', 'Direct'), ('contract_labour', 'Contract labour'),
                                                    ('direct_contract', 'Contract worker, paid by us')],
                                           db_default='direct'),
                ),
            ],
        ),
    ]
