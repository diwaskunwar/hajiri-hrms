"""
Careers webhook: jobs posted on a company website (outside Hajiri) and the applications it sends in.

* hiring_job.external_ref: the website's own id for the job (e.g. its slug). The webhook finds or makes the job by
  it, so every application for one website job lands on one Hajiri job. Jobs with a reference are posted by the
  website, so Hajiri's own careers page does not list them.

Add-only. Reversible.
"""
from django.db import migrations, models

FORWARD = """
ALTER TABLE public.hiring_job ADD COLUMN external_ref text;
ALTER TABLE public.hiring_job ADD CONSTRAINT hiring_job_external_ref_check
    CHECK ((external_ref IS NULL) OR ((char_length(external_ref) >= 1) AND (char_length(external_ref) <= 120)));
CREATE UNIQUE INDEX hiring_job_external_ref_key ON public.hiring_job (company_id, external_ref)
    WHERE (external_ref IS NOT NULL);
"""

REVERSE = """
DROP INDEX public.hiring_job_external_ref_key;
ALTER TABLE public.hiring_job DROP CONSTRAINT hiring_job_external_ref_check;
ALTER TABLE public.hiring_job DROP COLUMN external_ref;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0053_esign_roles'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.AddField(model_name='hiringjob', name='external_ref',
                                    field=models.TextField(blank=True, null=True)),
            ],
        ),
    ]
