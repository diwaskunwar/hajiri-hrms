"""
E-signatures: what each person does, and fields HR fills before sending.

* signature_signer.role: 'sign' (signs, and fills their fields), 'fill' (fills their fields, no signature) or 'view'
  (gets a copy: can open it and is told when it is complete; never acts). A 'fill' person who has finished has an
  approval signature but no signature image; a 'view' person stays pending.
* signature_request.prefilled: the fields HR filled in before sending (text, date, ticks, pictures such as a logo or
  stamp), kept as a record; they are printed into the document when it is sent.

Add-only. Reversible.
"""
from django.db import migrations, models

FORWARD = """
ALTER TABLE public.signature_signer ADD COLUMN role text DEFAULT 'sign' NOT NULL;
ALTER TABLE public.signature_signer ADD CONSTRAINT signature_signer_role_check
    CHECK ((role = ANY (ARRAY['sign'::text, 'fill'::text, 'view'::text])));
ALTER TABLE public.signature_signer DROP CONSTRAINT signature_signer_signed_check;
ALTER TABLE public.signature_signer ADD CONSTRAINT signature_signer_signed_check CHECK (
    ((status = 'signed'::text) = (signed_at IS NOT NULL))
    AND ((status <> 'signed'::text) OR ((approval_signature IS NOT NULL)
                                        AND ((role <> 'sign'::text) OR (signature_file_id IS NOT NULL))))
    AND ((role <> 'view'::text) OR (status = 'pending'::text)));
ALTER TABLE public.signature_request ADD COLUMN prefilled jsonb DEFAULT '[]'::jsonb NOT NULL;
ALTER TABLE public.signature_request ADD CONSTRAINT signature_request_prefilled_check
    CHECK ((jsonb_typeof(prefilled) = 'array'::text));
"""

REVERSE = """
ALTER TABLE public.signature_request DROP CONSTRAINT signature_request_prefilled_check;
ALTER TABLE public.signature_request DROP COLUMN prefilled;
ALTER TABLE public.signature_signer DROP CONSTRAINT signature_signer_signed_check;
ALTER TABLE public.signature_signer ADD CONSTRAINT signature_signer_signed_check CHECK (
    ((status = 'signed'::text) = (signed_at IS NOT NULL))
    AND ((status <> 'signed'::text) OR ((signature_file_id IS NOT NULL) AND (approval_signature IS NOT NULL))));
ALTER TABLE public.signature_signer DROP CONSTRAINT signature_signer_role_check;
ALTER TABLE public.signature_signer DROP COLUMN role;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0052_esign_initials'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.AddField(model_name='signaturesigner', name='role', field=models.TextField(db_default='sign')),
                migrations.AddField(model_name='signaturerequest', name='prefilled',
                                    field=models.JSONField(db_default=models.Value([], output_field=models.JSONField()))),
            ],
        ),
    ]
