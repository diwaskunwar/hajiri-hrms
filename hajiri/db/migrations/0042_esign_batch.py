"""
E-signatures: bulk sending. The same PDF sent to many employees becomes one request per employee (each signs their
own copy); signature_request.batch_id groups them so HR can follow, remind and void them together.

Add-only. Reversible.
"""
from django.db import migrations, models

FORWARD = """
ALTER TABLE public.signature_request ADD COLUMN batch_id uuid;
CREATE INDEX signature_request_batch_idx ON public.signature_request USING btree (batch_id) WHERE (batch_id IS NOT NULL);
"""

REVERSE = """
DROP INDEX public.signature_request_batch_idx;
ALTER TABLE public.signature_request DROP COLUMN batch_id;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0041_esign'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.AddField(
                    model_name='signaturerequest',
                    name='batch_id',
                    field=models.UUIDField(blank=True, null=True),
                ),
            ],
        ),
    ]
