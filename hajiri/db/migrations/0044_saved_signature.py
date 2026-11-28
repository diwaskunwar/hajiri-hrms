"""
E-signatures: a saved signature per person (saved_signature), so they set it up once and sign with it again. The PNG
is encrypted (field cipher, AAD saved_signature:<user id>). Removed with the account.

Add-only. Reversible.
"""
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
CREATE TABLE public.saved_signature (
    user_id uuid NOT NULL,
    image_enc bytea NOT NULL,
    sha256 text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT saved_signature_pkey PRIMARY KEY (user_id),
    CONSTRAINT saved_signature_sha_check CHECK ((sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT saved_signature_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.app_user(id) ON DELETE CASCADE
);
"""

REVERSE = """
DROP TABLE public.saved_signature;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0043_esign_field_values'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.CreateModel(
                    name='SavedSignature',
                    fields=[
                        ('user', models.OneToOneField(on_delete=django.db.models.deletion.DO_NOTHING, primary_key=True,
                                                      related_name='saved_signature', serialize=False,
                                                      to='hajiri.appuser')),
                        ('image_enc', models.BinaryField()),
                        ('sha256', models.TextField()),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('updated_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                    ],
                    options={'db_table': 'saved_signature'},
                ),
            ],
        ),
    ]
