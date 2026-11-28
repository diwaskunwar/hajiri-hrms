"""
E-signatures: initials. signature_signer.initials_file_id is the signer's initials (a small PNG, drawn or typed), used
in every initials box they have; null when they had none.

Add-only. Reversible.
"""
import django.db.models.deletion
from django.db import migrations, models

FORWARD = """
ALTER TABLE public.signature_signer ADD COLUMN initials_file_id uuid;
ALTER TABLE public.signature_signer ADD CONSTRAINT signature_signer_initials_file_id_fkey
    FOREIGN KEY (initials_file_id) REFERENCES public.stored_file(id);
"""

REVERSE = """
ALTER TABLE public.signature_signer DROP CONSTRAINT signature_signer_initials_file_id_fkey;
ALTER TABLE public.signature_signer DROP COLUMN initials_file_id;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0051_preferences'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.AddField(
                    model_name='signaturesigner',
                    name='initials_file',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING,
                                            related_name='signature_signers_initials', to='hajiri.storedfile'),
                ),
            ],
        ),
    ]
