"""
Per-person preferences (0051_preferences).

* user_preference: one person's own settings that follow them to any device, by key: 'appearance' (theme, light or
  dark, density, text size, motion, glass) and 'nav' (hidden menu entries, pinned shortcuts, section order).

Add-only. Reversible.
"""
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
CREATE TABLE public.user_preference (
    id uuid DEFAULT uuidv7() NOT NULL,
    user_id uuid NOT NULL,
    key text NOT NULL,
    value jsonb NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT user_preference_pkey PRIMARY KEY (id),
    CONSTRAINT user_preference_user_key_uniq UNIQUE (user_id, key),
    CONSTRAINT user_preference_key_check CHECK ((key = ANY (ARRAY['appearance'::text, 'nav'::text]))),
    CONSTRAINT user_preference_value_size CHECK ((octet_length((value)::text) <= 20000)),
    CONSTRAINT user_preference_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.app_user(id) ON DELETE CASCADE
);
"""

REVERSE = """
DROP TABLE public.user_preference;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0050_personal'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.CreateModel(
                    name='UserPreference',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('key', models.TextField()),
                        ('value', models.JSONField()),
                        ('updated_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('user', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='preferences', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'user_preference',
                        'constraints': [models.UniqueConstraint(fields=('user', 'key'), name='user_preference_user_key_uniq')],
                    },
                ),
            ],
        ),
    ]
