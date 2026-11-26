"""
Account recovery: password resets by HR or an administrator, and by
the account holder through an e-mailed link.

* password_reset_token: one row per reset link. Only a keyed hash of the token is stored, with a keyed hash of the
  password hash it was issued against, so a link dies when the password changes. Rows are marked used or revoked,
  never deleted (the runtime role gets no DELETE, hajiri/db/privileges.py). The database refuses a lifetime over a day
  and a row that is both used and revoked.
* app_user.password_expires_at: when a temporary password given by HR stops working (NULL: it does not expire).
* rate_limit_event.scope: two more limits, 'password_reset' (reset requests and failed reset links) and 'reauth'
  (wrong current password or code while signed in).

Schema only: no existing row changes.
"""
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

OLD_SCOPES = "'login_address'::text, 'login_account'::text, 'careers_apply'::text, 'kiosk_pin'::text"
NEW_SCOPES = OLD_SCOPES + ", 'password_reset'::text, 'reauth'::text"

FORWARD = f"""
ALTER TABLE public.app_user ADD COLUMN password_expires_at timestamp with time zone;

CREATE TABLE public.password_reset_token (
    id uuid DEFAULT uuidv7() NOT NULL,
    user_id uuid NOT NULL,
    token_hash text NOT NULL,
    password_fingerprint text NOT NULL,
    purpose text NOT NULL,
    created_by uuid,
    expires_at timestamp with time zone NOT NULL,
    used_at timestamp with time zone,
    revoked_at timestamp with time zone,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT password_reset_token_pkey PRIMARY KEY (id),
    CONSTRAINT password_reset_token_token_hash_key UNIQUE (token_hash),
    CONSTRAINT password_reset_token_purpose_check CHECK ((purpose = ANY (ARRAY['self'::text, 'admin'::text]))),
    CONSTRAINT password_reset_token_issuer_check CHECK (((purpose = 'self'::text) = (created_by IS NULL))),
    CONSTRAINT password_reset_token_lifetime_check CHECK (((expires_at > created_at)
        AND (expires_at <= (created_at + '1 day'::interval)))),
    CONSTRAINT password_reset_token_once_check CHECK (((used_at IS NULL) OR (revoked_at IS NULL))),
    CONSTRAINT password_reset_token_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.app_user(id),
    CONSTRAINT password_reset_token_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id)
);
CREATE INDEX password_reset_token_open_idx ON public.password_reset_token USING btree (user_id)
    WHERE ((used_at IS NULL) AND (revoked_at IS NULL));

ALTER TABLE public.rate_limit_event DROP CONSTRAINT rate_limit_event_scope_check;
ALTER TABLE public.rate_limit_event ADD CONSTRAINT rate_limit_event_scope_check CHECK ((scope = ANY (ARRAY[{NEW_SCOPES}])));
"""

BACKWARD = f"""
DELETE FROM public.rate_limit_event WHERE scope IN ('password_reset', 'reauth');
ALTER TABLE public.rate_limit_event DROP CONSTRAINT rate_limit_event_scope_check;
ALTER TABLE public.rate_limit_event ADD CONSTRAINT rate_limit_event_scope_check CHECK ((scope = ANY (ARRAY[{OLD_SCOPES}])));
DROP TABLE public.password_reset_token;
ALTER TABLE public.app_user DROP COLUMN password_expires_at;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0028_industrial_pay'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, BACKWARD)],
            state_operations=[
                migrations.AddField(
                    model_name='appuser',
                    name='password_expires_at',
                    field=models.DateTimeField(blank=True, null=True),
                ),
                migrations.CreateModel(
                    name='PasswordResetToken',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()),
                                                primary_key=True, serialize=False)),
                        ('token_hash', models.TextField(unique=True)),
                        ('password_fingerprint', models.TextField()),
                        ('purpose', models.TextField(choices=[
                            ('self', 'Asked for by the account holder (e-mailed link)'),
                            ('admin', 'Issued by HR or an administrator')])),
                        ('expires_at', models.DateTimeField()),
                        ('used_at', models.DateTimeField(blank=True, null=True)),
                        ('revoked_at', models.DateTimeField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('user', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING,
                                                   related_name='password_reset_tokens', to='hajiri.appuser')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True,
                                                         on_delete=django.db.models.deletion.DO_NOTHING,
                                                         related_name='password_reset_tokens_issued',
                                                         to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'password_reset_token',
                        'indexes': [models.Index(condition=models.Q(('revoked_at__isnull', True), ('used_at__isnull', True)),
                                                 fields=['user'], name='password_reset_token_open_idx')],
                    },
                ),
                migrations.AlterField(
                    model_name='ratelimitevent',
                    name='scope',
                    field=models.TextField(choices=[
                        ('login_address', 'Failed sign-ins from one network'),
                        ('login_account', 'Failed sign-ins for one account from one network'),
                        ('careers_apply', 'Careers applications from one network'),
                        ('kiosk_pin', 'Wrong kiosk PINs for one employee at one kiosk'),
                        ('password_reset', 'Password reset requests and failed reset links'),
                        ('reauth', 'Wrong current password or code while signed in')]),
                ),
            ],
        ),
    ]
