"""
E-signatures (hajiri/esign): PDFs sent to employees to sign.

* signature_request: the document (the original stored file and its SHA-256, never changed), its status, whether
  signers go in order, and the signed PDF once everyone has signed.
* signature_signer: each employee who signs, where their signature goes on the page, and what they did (viewed,
  signed, declined), with the address, consent text and Hajiri's Ed25519 approval signature over what they signed.
* signature_event: the audit trail of a request, append-only (a trigger refuses UPDATE and DELETE for every role).

Add-only. Reversible.
"""
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
CREATE TABLE public.signature_request (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    title text NOT NULL,
    message text,
    original_file_id uuid NOT NULL,
    original_sha256 text NOT NULL,
    page_count integer NOT NULL,
    signed_file_id uuid,
    signed_sha256 text,
    status text DEFAULT 'draft'::text NOT NULL,
    sequential boolean DEFAULT false NOT NULL,
    due_on date,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    sent_at timestamp with time zone,
    completed_at timestamp with time zone,
    voided_at timestamp with time zone,
    voided_by uuid,
    void_reason text,
    CONSTRAINT signature_request_pkey PRIMARY KEY (id),
    CONSTRAINT signature_request_title_check CHECK (((length(title) >= 1) AND (length(title) <= 200))),
    CONSTRAINT signature_request_message_check CHECK (((message IS NULL) OR (length(message) <= 2000))),
    CONSTRAINT signature_request_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'sent'::text, 'completed'::text,
        'declined'::text, 'voided'::text]))),
    CONSTRAINT signature_request_sha_check CHECK ((original_sha256 ~ '^[0-9a-f]{64}$'::text)),
    CONSTRAINT signature_request_pages_check CHECK ((page_count >= 1)),
    CONSTRAINT signature_request_completed_check CHECK (((status = 'completed'::text) = (signed_file_id IS NOT NULL))
        AND ((signed_file_id IS NULL) = (signed_sha256 IS NULL))),
    CONSTRAINT signature_request_sent_check CHECK (((status = 'draft'::text) OR (sent_at IS NOT NULL) OR (status = 'voided'::text))),
    CONSTRAINT signature_request_void_check CHECK (((status = 'voided'::text) = (voided_at IS NOT NULL))),
    CONSTRAINT signature_request_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT signature_request_original_file_id_fkey FOREIGN KEY (original_file_id) REFERENCES public.stored_file(id),
    CONSTRAINT signature_request_signed_file_id_fkey FOREIGN KEY (signed_file_id) REFERENCES public.stored_file(id),
    CONSTRAINT signature_request_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id),
    CONSTRAINT signature_request_voided_by_fkey FOREIGN KEY (voided_by) REFERENCES public.app_user(id)
);
CREATE INDEX signature_request_company_idx ON public.signature_request USING btree (company_id, status, created_at DESC);

CREATE TABLE public.signature_signer (
    id uuid DEFAULT uuidv7() NOT NULL,
    request_id uuid NOT NULL,
    employee_id uuid NOT NULL,
    user_id uuid NOT NULL,
    name text NOT NULL,
    email text NOT NULL,
    sort_order smallint DEFAULT 0 NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    placements jsonb DEFAULT '[]'::jsonb NOT NULL,
    viewed_at timestamp with time zone,
    signed_at timestamp with time zone,
    declined_at timestamp with time zone,
    decline_reason text,
    signature_file_id uuid,
    ip text,
    user_agent text,
    consent text,
    approval_payload text,
    approval_signature text,
    CONSTRAINT signature_signer_pkey PRIMARY KEY (id),
    CONSTRAINT signature_signer_request_employee_key UNIQUE (request_id, employee_id),
    CONSTRAINT signature_signer_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'signed'::text, 'declined'::text]))),
    CONSTRAINT signature_signer_placements_check CHECK ((jsonb_typeof(placements) = 'array'::text)),
    CONSTRAINT signature_signer_signed_check CHECK (((status = 'signed'::text) = (signed_at IS NOT NULL))
        AND ((status <> 'signed'::text) OR ((signature_file_id IS NOT NULL) AND (approval_signature IS NOT NULL)))),
    CONSTRAINT signature_signer_declined_check CHECK (((status = 'declined'::text) = (declined_at IS NOT NULL))),
    CONSTRAINT signature_signer_request_id_fkey FOREIGN KEY (request_id) REFERENCES public.signature_request(id) ON DELETE CASCADE,
    CONSTRAINT signature_signer_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES public.employee(id),
    CONSTRAINT signature_signer_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.app_user(id),
    CONSTRAINT signature_signer_signature_file_id_fkey FOREIGN KEY (signature_file_id) REFERENCES public.stored_file(id)
);
CREATE INDEX signature_signer_user_idx ON public.signature_signer USING btree (user_id, status);

CREATE TABLE public.signature_event (
    id uuid DEFAULT uuidv7() NOT NULL,
    request_id uuid NOT NULL,
    signer_id uuid,
    actor_id uuid,
    kind text NOT NULL,
    ip text,
    detail jsonb DEFAULT '{}'::jsonb NOT NULL,
    at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT signature_event_pkey PRIMARY KEY (id),
    CONSTRAINT signature_event_kind_check CHECK ((kind = ANY (ARRAY['created'::text, 'updated'::text, 'sent'::text,
        'viewed'::text, 'signed'::text, 'declined'::text, 'reminded'::text, 'voided'::text, 'completed'::text]))),
    CONSTRAINT signature_event_request_id_fkey FOREIGN KEY (request_id) REFERENCES public.signature_request(id),
    CONSTRAINT signature_event_signer_id_fkey FOREIGN KEY (signer_id) REFERENCES public.signature_signer(id),
    CONSTRAINT signature_event_actor_id_fkey FOREIGN KEY (actor_id) REFERENCES public.app_user(id)
);
CREATE INDEX signature_event_request_idx ON public.signature_event USING btree (request_id, at);

CREATE FUNCTION public.signature_event_append_only() RETURNS trigger
    LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'signature_event is append-only';
END
$$;
CREATE TRIGGER signature_event_append_only BEFORE UPDATE OR DELETE ON public.signature_event
    FOR EACH ROW EXECUTE FUNCTION public.signature_event_append_only();
"""

REVERSE = """
DROP TABLE public.signature_event;
DROP FUNCTION public.signature_event_append_only();
DROP TABLE public.signature_signer;
DROP TABLE public.signature_request;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0040_direct_contract_workers'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.CreateModel(
                    name='SignatureRequest',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('title', models.TextField()),
                        ('message', models.TextField(blank=True, null=True)),
                        ('original_sha256', models.TextField()),
                        ('page_count', models.IntegerField()),
                        ('signed_sha256', models.TextField(blank=True, null=True)),
                        ('status', models.TextField(choices=[('draft', 'Draft'), ('sent', 'Out for signing'), ('completed', 'Completed'), ('declined', 'Declined'), ('voided', 'Voided')], db_default='draft')),
                        ('sequential', models.BooleanField(db_default=False)),
                        ('due_on', models.DateField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('updated_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('sent_at', models.DateTimeField(blank=True, null=True)),
                        ('completed_at', models.DateTimeField(blank=True, null=True)),
                        ('voided_at', models.DateTimeField(blank=True, null=True)),
                        ('void_reason', models.TextField(blank=True, null=True)),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='signature_requests', to='hajiri.company')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='signature_requests_created', to='hajiri.appuser')),
                        ('original_file', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='signature_requests_original', to='hajiri.storedfile')),
                        ('signed_file', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='signature_requests_signed', to='hajiri.storedfile')),
                        ('voided_by', models.ForeignKey(blank=True, db_column='voided_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='signature_requests_voided', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'signature_request',
                    },
                ),
                migrations.CreateModel(
                    name='SignatureSigner',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('name', models.TextField()),
                        ('email', models.TextField()),
                        ('sort_order', models.SmallIntegerField(db_default=0)),
                        ('status', models.TextField(choices=[('pending', 'Waiting'), ('signed', 'Signed'), ('declined', 'Declined')], db_default='pending')),
                        ('placements', models.JSONField(db_default=models.Value([], output_field=models.JSONField()))),
                        ('viewed_at', models.DateTimeField(blank=True, null=True)),
                        ('signed_at', models.DateTimeField(blank=True, null=True)),
                        ('declined_at', models.DateTimeField(blank=True, null=True)),
                        ('decline_reason', models.TextField(blank=True, null=True)),
                        ('ip', models.TextField(blank=True, null=True)),
                        ('user_agent', models.TextField(blank=True, null=True)),
                        ('consent', models.TextField(blank=True, null=True)),
                        ('approval_payload', models.TextField(blank=True, null=True)),
                        ('approval_signature', models.TextField(blank=True, null=True)),
                        ('employee', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='signature_signers', to='hajiri.employee')),
                        ('request', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='signers', to='hajiri.signaturerequest')),
                        ('signature_file', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='signature_signers', to='hajiri.storedfile')),
                        ('user', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='signature_signers', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'signature_signer',
                        'unique_together': {('request', 'employee')},
                    },
                ),
                migrations.CreateModel(
                    name='SignatureEvent',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('kind', models.TextField()),
                        ('ip', models.TextField(blank=True, null=True)),
                        ('detail', models.JSONField(db_default=models.Value({}, output_field=models.JSONField()))),
                        ('at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('actor', models.ForeignKey(blank=True, db_column='actor_id', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='signature_events', to='hajiri.appuser')),
                        ('request', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='events', to='hajiri.signaturerequest')),
                        ('signer', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='events', to='hajiri.signaturesigner')),
                    ],
                    options={
                        'db_table': 'signature_event',
                    },
                ),
            ],
        ),
    ]
