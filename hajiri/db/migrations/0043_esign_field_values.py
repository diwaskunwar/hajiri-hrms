"""
E-signatures: what each signer typed into their fields. signature_signer.field_values holds one entry per placement
(null for a signature box, the text for name, date and labelled text fields), in the placements' order.

Add-only. Reversible.
"""
from django.db import migrations, models

FORWARD = """
ALTER TABLE public.signature_signer ADD COLUMN field_values jsonb DEFAULT '[]'::jsonb NOT NULL;
ALTER TABLE public.signature_signer ADD CONSTRAINT signature_signer_field_values_check
    CHECK ((jsonb_typeof(field_values) = 'array'::text));
"""

REVERSE = """
ALTER TABLE public.signature_signer DROP CONSTRAINT signature_signer_field_values_check;
ALTER TABLE public.signature_signer DROP COLUMN field_values;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0042_esign_batch'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.AddField(
                    model_name='signaturesigner',
                    name='field_values',
                    field=models.JSONField(db_default=models.Value([], output_field=models.JSONField())),
                ),
            ],
        ),
    ]
