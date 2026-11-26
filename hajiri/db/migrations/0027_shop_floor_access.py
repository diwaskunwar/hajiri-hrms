"""
Industrial baseline, shop-floor access:

* branch_device_user: a terminal user number (PIN) that holds on every terminal of a branch, dated. A mapping on the
  terminal itself (device_user_map) still wins; this one is the fallback, so a plant with many terminals maps a worker
  once. Like device_user_map it stores the terminal's user number as typed (it is an identifier on the terminal, not
  a secret). The gateway reads it, so its database role needs SELECT on this table.
* employee_badge: a printed badge HR issues for the kiosk camera. Its code is a random selector (40 bits, stored as is:
  it finds the badge and is its printed number) and a random secret (80 bits) stored only as a password hash
  (core/crypto.hash_password, pepper id and rehashing as for passwords). The code
  is shown once when issued; one live badge per person.
* sign_in_pin: an HR-issued PIN for signing in with the employee code, for accounts that only have the employee role.
  Stored only as a password hash (core/crypto.hash_password); retired after too many wrong attempts in a row.

Add-only and reversible.
"""
import django.contrib.postgres.fields.ranges
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
CREATE TABLE public.branch_device_user (
    branch_id uuid NOT NULL,
    device_user_pin text NOT NULL,
    valid daterange NOT NULL,
    employee_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    created_by uuid,
    CONSTRAINT branch_device_user_pkey PRIMARY KEY (branch_id, device_user_pin, valid WITHOUT OVERLAPS),
    CONSTRAINT branch_device_user_employee_key UNIQUE (employee_id, branch_id, valid WITHOUT OVERLAPS),
    CONSTRAINT branch_device_user_valid_check CHECK ((NOT isempty(valid))),
    CONSTRAINT branch_device_user_pin_check CHECK ((device_user_pin ~ '^[0-9A-Za-z]{1,24}$')),
    CONSTRAINT branch_device_user_branch_id_fkey FOREIGN KEY (branch_id) REFERENCES public.branch(id),
    CONSTRAINT branch_device_user_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES public.employee(id),
    CONSTRAINT branch_device_user_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id)
);

CREATE TABLE public.employee_badge (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    employee_id uuid NOT NULL,
    selector text NOT NULL,
    secret_hash text NOT NULL,
    issued_at timestamp with time zone DEFAULT now() NOT NULL,
    issued_by uuid,
    revoked_at timestamp with time zone,
    revoked_by uuid,
    CONSTRAINT employee_badge_pkey PRIMARY KEY (id),
    CONSTRAINT employee_badge_selector_key UNIQUE (selector),
    CONSTRAINT employee_badge_selector_check CHECK ((selector ~ '^[0-9A-HJKMNP-TV-Z]{8}$')),
    CONSTRAINT employee_badge_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT employee_badge_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES public.employee(id),
    CONSTRAINT employee_badge_issued_by_fkey FOREIGN KEY (issued_by) REFERENCES public.app_user(id),
    CONSTRAINT employee_badge_revoked_by_fkey FOREIGN KEY (revoked_by) REFERENCES public.app_user(id)
);
CREATE UNIQUE INDEX employee_badge_one_live ON public.employee_badge USING btree (employee_id) WHERE (revoked_at IS NULL);

CREATE TABLE public.sign_in_pin (
    user_id uuid NOT NULL,
    pin_hash text NOT NULL,
    failed_count integer DEFAULT 0 NOT NULL,
    issued_at timestamp with time zone DEFAULT now() NOT NULL,
    issued_by uuid,
    retired_at timestamp with time zone,
    CONSTRAINT sign_in_pin_pkey PRIMARY KEY (user_id),
    CONSTRAINT sign_in_pin_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.app_user(id),
    CONSTRAINT sign_in_pin_issued_by_fkey FOREIGN KEY (issued_by) REFERENCES public.app_user(id)
);
"""

REVERSE = """
DROP TABLE public.sign_in_pin;
DROP TABLE public.employee_badge;
DROP TABLE public.branch_device_user;
"""

NOW = django.db.models.functions.datetime.Now


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0026_working_time_rule_proposed'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.CreateModel(
                    name='BranchDeviceUser',
                    fields=[
                        ('pk', models.CompositePrimaryKey('branch_id', 'device_user_pin', 'valid', blank=True, editable=False, primary_key=True, serialize=False)),
                        ('device_user_pin', models.TextField()),
                        ('valid', django.contrib.postgres.fields.ranges.DateRangeField()),
                        ('created_at', models.DateTimeField(db_default=NOW())),
                        ('branch', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='device_users', to='hajiri.branch')),
                        ('employee', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='branch_device_users', to='hajiri.employee')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                    ],
                    options={'db_table': 'branch_device_user'},
                ),
                migrations.CreateModel(
                    name='EmployeeBadge',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('selector', models.TextField(unique=True)),
                        ('secret_hash', models.TextField()),
                        ('issued_at', models.DateTimeField(db_default=NOW())),
                        ('revoked_at', models.DateTimeField(blank=True, null=True)),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='badges', to='hajiri.company')),
                        ('employee', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='badges', to='hajiri.employee')),
                        ('issued_by', models.ForeignKey(blank=True, db_column='issued_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                        ('revoked_by', models.ForeignKey(blank=True, db_column='revoked_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                    ],
                    options={'db_table': 'employee_badge'},
                ),
                migrations.CreateModel(
                    name='SignInPin',
                    fields=[
                        ('user', models.OneToOneField(on_delete=django.db.models.deletion.DO_NOTHING, primary_key=True, related_name='sign_in_pin', serialize=False, to='hajiri.appuser')),
                        ('pin_hash', models.TextField()),
                        ('failed_count', models.IntegerField(db_default=0)),
                        ('issued_at', models.DateTimeField(db_default=NOW())),
                        ('retired_at', models.DateTimeField(blank=True, null=True)),
                        ('issued_by', models.ForeignKey(blank=True, db_column='issued_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                    ],
                    options={'db_table': 'sign_in_pin'},
                ),
            ],
        ),
    ]
