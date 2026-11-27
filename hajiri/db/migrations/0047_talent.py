"""
Talent (Phase 3).

* preboarding_invite, preboarding_file: the candidate's tokened pre-boarding link (offer accepted with a typed signature,
  then personal, bank and ID details, encrypted, and documents), applied to the employee record at hire.
* lifecycle_task / lifecycle_template_task gain `requirement` (none, upload, acknowledge) and the proof; the database
  refuses a task done without what it asked for. Assignee type 'buddy', with lifecycle_case.buddy_employee_id.
* perf_kpi.family_id: the KPI library per job family. perf_review.potential (1-3) for the 9-box.

rate_limit_event gains the 'preboarding' scope. Add-only. Reversible (buddy tasks fall back to HR).
"""
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
CREATE TABLE public.preboarding_invite (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    application_id uuid NOT NULL,
    offer_id uuid NOT NULL,
    token_hash text NOT NULL,
    expires_at timestamp with time zone NOT NULL,
    status text DEFAULT 'sent'::text NOT NULL,
    opened_at timestamp with time zone,
    accepted_name text,
    responded_at timestamp with time zone,
    responded_ip text,
    letter_sha256 text,
    decline_reason text,
    details_enc bytea,
    submitted_at timestamp with time zone,
    applied_to_employee_id uuid,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT preboarding_invite_pkey PRIMARY KEY (id),
    CONSTRAINT preboarding_invite_token_hash_key UNIQUE (token_hash),
    CONSTRAINT preboarding_invite_status_check CHECK ((status = ANY (ARRAY['sent'::text, 'accepted'::text, 'declined'::text, 'submitted'::text, 'revoked'::text]))),
    -- Accepting records who (typed name), when, from where and which letter (its hash).
    CONSTRAINT preboarding_invite_accept_check CHECK (((status <> ALL (ARRAY['accepted'::text, 'submitted'::text])) OR
        ((accepted_name IS NOT NULL) AND (responded_at IS NOT NULL) AND (letter_sha256 IS NOT NULL)))),
    CONSTRAINT preboarding_invite_submitted_check CHECK (((status = 'submitted'::text) = (submitted_at IS NOT NULL))),
    CONSTRAINT preboarding_invite_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT preboarding_invite_application_id_fkey FOREIGN KEY (application_id) REFERENCES public.hiring_application(id) ON DELETE CASCADE,
    CONSTRAINT preboarding_invite_offer_id_fkey FOREIGN KEY (offer_id) REFERENCES public.hiring_offer(id) ON DELETE CASCADE,
    CONSTRAINT preboarding_invite_applied_fkey FOREIGN KEY (applied_to_employee_id) REFERENCES public.employee(id) ON DELETE SET NULL,
    CONSTRAINT preboarding_invite_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id)
);
-- One live link per offer.
CREATE UNIQUE INDEX preboarding_invite_live_key ON public.preboarding_invite USING btree (offer_id) WHERE (status <> 'revoked'::text);

CREATE TABLE public.preboarding_file (
    id uuid DEFAULT uuidv7() NOT NULL,
    invite_id uuid NOT NULL,
    kind text NOT NULL,
    file_id uuid NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT preboarding_file_pkey PRIMARY KEY (id),
    CONSTRAINT preboarding_file_kind_check CHECK ((kind = ANY (ARRAY['citizenship'::text, 'pan'::text, 'photo'::text, 'academic'::text, 'experience'::text, 'other'::text]))),
    CONSTRAINT preboarding_file_invite_id_fkey FOREIGN KEY (invite_id) REFERENCES public.preboarding_invite(id) ON DELETE CASCADE,
    CONSTRAINT preboarding_file_file_id_fkey FOREIGN KEY (file_id) REFERENCES public.stored_file(id)
);
CREATE INDEX preboarding_file_invite_idx ON public.preboarding_file USING btree (invite_id);

ALTER TABLE public.lifecycle_case ADD COLUMN buddy_employee_id uuid;
ALTER TABLE public.lifecycle_case
    ADD CONSTRAINT lifecycle_case_buddy_fkey FOREIGN KEY (buddy_employee_id) REFERENCES public.employee(id) ON DELETE SET NULL,
    ADD CONSTRAINT lifecycle_case_buddy_check CHECK (((buddy_employee_id IS NULL) OR (buddy_employee_id <> employee_id)));

ALTER TABLE public.lifecycle_task
    ADD COLUMN requirement text DEFAULT 'none'::text NOT NULL,
    ADD COLUMN proof_file_id uuid,
    ADD COLUMN acknowledged_at timestamp with time zone;
ALTER TABLE public.lifecycle_task
    DROP CONSTRAINT lifecycle_task_assignee_type_check,
    ADD CONSTRAINT lifecycle_task_assignee_type_check CHECK ((assignee_type = ANY (ARRAY['hr'::text, 'manager'::text, 'employee'::text, 'user'::text, 'buddy'::text]))),
    ADD CONSTRAINT lifecycle_task_requirement_check CHECK ((requirement = ANY (ARRAY['none'::text, 'upload'::text, 'acknowledge'::text]))),
    -- A task done (not skipped) shows what its requirement asked for.
    ADD CONSTRAINT lifecycle_task_requirement_met_check CHECK (((status <> 'done'::text) OR (requirement = 'none'::text) OR
        ((requirement = 'upload'::text) AND (proof_file_id IS NOT NULL)) OR ((requirement = 'acknowledge'::text) AND (acknowledged_at IS NOT NULL)))),
    ADD CONSTRAINT lifecycle_task_proof_file_fkey FOREIGN KEY (proof_file_id) REFERENCES public.stored_file(id);

ALTER TABLE public.lifecycle_template_task ADD COLUMN requirement text DEFAULT 'none'::text NOT NULL;
ALTER TABLE public.lifecycle_template_task
    DROP CONSTRAINT lifecycle_template_task_assignee_type_check,
    ADD CONSTRAINT lifecycle_template_task_assignee_type_check CHECK ((assignee_type = ANY (ARRAY['hr'::text, 'manager'::text, 'employee'::text, 'user'::text, 'buddy'::text]))),
    ADD CONSTRAINT lifecycle_template_task_requirement_check CHECK ((requirement = ANY (ARRAY['none'::text, 'upload'::text, 'acknowledge'::text])));

ALTER TABLE public.perf_kpi ADD COLUMN family_id uuid;
ALTER TABLE public.perf_kpi
    ADD CONSTRAINT perf_kpi_family_id_fkey FOREIGN KEY (family_id) REFERENCES public.job_family(id) ON DELETE SET NULL;

ALTER TABLE public.rate_limit_event DROP CONSTRAINT rate_limit_event_scope_check;
ALTER TABLE public.rate_limit_event ADD CONSTRAINT rate_limit_event_scope_check CHECK ((scope = ANY (ARRAY['login_address'::text, 'login_account'::text, 'careers_apply'::text, 'kiosk_pin'::text, 'password_reset'::text, 'reauth'::text, 'preboarding'::text])));

ALTER TABLE public.perf_review ADD COLUMN potential smallint;
ALTER TABLE public.perf_review
    ADD CONSTRAINT perf_review_potential_check CHECK (((potential IS NULL) OR ((potential >= 1) AND (potential <= 3))));
"""

REVERSE = """
DELETE FROM public.rate_limit_event WHERE scope = 'preboarding';
ALTER TABLE public.rate_limit_event DROP CONSTRAINT rate_limit_event_scope_check;
ALTER TABLE public.rate_limit_event ADD CONSTRAINT rate_limit_event_scope_check CHECK ((scope = ANY (ARRAY['login_address'::text, 'login_account'::text, 'careers_apply'::text, 'kiosk_pin'::text, 'password_reset'::text, 'reauth'::text])));
ALTER TABLE public.perf_review DROP CONSTRAINT perf_review_potential_check;
ALTER TABLE public.perf_review DROP COLUMN potential;
ALTER TABLE public.perf_kpi DROP CONSTRAINT perf_kpi_family_id_fkey;
ALTER TABLE public.perf_kpi DROP COLUMN family_id;
UPDATE public.lifecycle_template_task SET assignee_type = 'hr' WHERE assignee_type = 'buddy';
ALTER TABLE public.lifecycle_template_task DROP CONSTRAINT lifecycle_template_task_requirement_check,
    DROP CONSTRAINT lifecycle_template_task_assignee_type_check,
    ADD CONSTRAINT lifecycle_template_task_assignee_type_check CHECK ((assignee_type = ANY (ARRAY['hr'::text, 'manager'::text, 'employee'::text, 'user'::text])));
ALTER TABLE public.lifecycle_template_task DROP COLUMN requirement;
UPDATE public.lifecycle_task SET assignee_type = 'hr' WHERE assignee_type = 'buddy';
ALTER TABLE public.lifecycle_task DROP CONSTRAINT lifecycle_task_proof_file_fkey, DROP CONSTRAINT lifecycle_task_requirement_met_check,
    DROP CONSTRAINT lifecycle_task_requirement_check, DROP CONSTRAINT lifecycle_task_assignee_type_check,
    ADD CONSTRAINT lifecycle_task_assignee_type_check CHECK ((assignee_type = ANY (ARRAY['hr'::text, 'manager'::text, 'employee'::text, 'user'::text])));
ALTER TABLE public.lifecycle_task DROP COLUMN acknowledged_at, DROP COLUMN proof_file_id, DROP COLUMN requirement;
ALTER TABLE public.lifecycle_case DROP CONSTRAINT lifecycle_case_buddy_check, DROP CONSTRAINT lifecycle_case_buddy_fkey;
ALTER TABLE public.lifecycle_case DROP COLUMN buddy_employee_id;
DROP TABLE public.preboarding_file;
DROP TABLE public.preboarding_invite;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0046_jobs'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[

                migrations.AddField(
                    model_name='lifecyclecase',
                    name='buddy_employee',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='lifecycle_cases_as_buddy', to='hajiri.employee'),
                ),
                migrations.AddField(
                    model_name='lifecycletask',
                    name='acknowledged_at',
                    field=models.DateTimeField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='lifecycletask',
                    name='proof_file',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='lifecycle_tasks', to='hajiri.storedfile'),
                ),
                migrations.AddField(
                    model_name='lifecycletask',
                    name='requirement',
                    field=models.TextField(choices=[('none', 'Tick off'), ('upload', 'Upload a file'), ('acknowledge', 'Read and acknowledge')], db_default='none'),
                ),
                migrations.AddField(
                    model_name='lifecycletemplatetask',
                    name='requirement',
                    field=models.TextField(choices=[('none', 'Tick off'), ('upload', 'Upload a file'), ('acknowledge', 'Read and acknowledge')], db_default='none'),
                ),
                migrations.AddField(
                    model_name='perfkpi',
                    name='family',
                    field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='kpis', to='hajiri.jobfamily'),
                ),
                migrations.AddField(
                    model_name='perfreview',
                    name='potential',
                    field=models.SmallIntegerField(blank=True, null=True),
                ),
                migrations.AlterField(
                    model_name='lifecycletask',
                    name='assignee_type',
                    field=models.TextField(choices=[('hr', 'HR'), ('manager', 'Manager'), ('employee', 'Employee'), ('user', 'User'), ('buddy', 'Buddy')]),
                ),
                migrations.AlterField(
                    model_name='lifecycletemplatetask',
                    name='assignee_type',
                    field=models.TextField(choices=[('hr', 'HR'), ('manager', 'Manager'), ('employee', 'Employee'), ('user', 'User'), ('buddy', 'Buddy')]),
                ),
                migrations.CreateModel(
                    name='PreboardingInvite',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('token_hash', models.TextField(unique=True)),
                        ('expires_at', models.DateTimeField()),
                        ('status', models.TextField(choices=[('sent', 'Sent'), ('accepted', 'Offer accepted'), ('declined', 'Offer declined'), ('submitted', 'Details sent'), ('revoked', 'Revoked')], db_default='sent')),
                        ('opened_at', models.DateTimeField(blank=True, null=True)),
                        ('accepted_name', models.TextField(blank=True, null=True)),
                        ('responded_at', models.DateTimeField(blank=True, null=True)),
                        ('responded_ip', models.TextField(blank=True, null=True)),
                        ('letter_sha256', models.TextField(blank=True, null=True)),
                        ('decline_reason', models.TextField(blank=True, null=True)),
                        ('details_enc', models.BinaryField(blank=True, null=True)),
                        ('submitted_at', models.DateTimeField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('application', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='preboarding_invites', to='hajiri.hiringapplication')),
                        ('applied_to_employee', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.employee')),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='preboarding_invites', to='hajiri.company')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.appuser')),
                        ('offer', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='preboarding_invites', to='hajiri.hiringoffer')),
                    ],
                    options={
                        'db_table': 'preboarding_invite',
                    },
                ),
                migrations.CreateModel(
                    name='PreboardingFile',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('kind', models.TextField()),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('file', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='hajiri.storedfile')),
                        ('invite', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='files', to='hajiri.preboardinginvite')),
                    ],
                    options={
                        'db_table': 'preboarding_file',
                    },
                ),
                migrations.AlterField(
                    model_name='ratelimitevent',
                    name='scope',
                    field=models.TextField(choices=[('login_address', 'Failed sign-ins from one network'), ('login_account', 'Failed sign-ins for one account from one network'), ('careers_apply', 'Careers applications from one network'), ('kiosk_pin', 'Wrong kiosk PINs for one employee at one kiosk'), ('password_reset', 'Password reset requests and failed reset links'), ('reauth', 'Wrong current password or code while signed in'), ('preboarding', 'Pre-boarding link requests from one network')]),
                ),
            ],
        ),
    ]
