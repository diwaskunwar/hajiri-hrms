"""
Contractor payments (hajiri/contractors): paying labour suppliers, individual contractors
and contract workers outside payroll.

* contractor gains `kind` ('labour_supplier', what every existing row is, or 'individual'), VAT registration, a TDS
  category and bank details (the account number encrypted, AAD contractor:<id>:bank, its last four digits in clear).
* contract_rate: what the company agreed to pay, dated, for a contractor (optionally one worker category of its
  workers) or for one worker.
* contractor_payment and contractor_payment_line: one bill or wage sheet, its lines, VAT, TDS, the approval (signed)
  and the payment record. A correction names the payment it corrects.

Add-only: existing suppliers become kind 'labour_supplier' with no VAT, TDS or bank details and work as before.
Reversible.
"""
import django.contrib.postgres.fields.ranges
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
ALTER TABLE public.contractor
    ADD COLUMN kind text DEFAULT 'labour_supplier'::text NOT NULL,
    ADD COLUMN vat_registered boolean DEFAULT false NOT NULL,
    ADD COLUMN vat_no text,
    ADD COLUMN tds_category text,
    ADD COLUMN bank_name text,
    ADD COLUMN bank_branch text,
    ADD COLUMN bank_account_name text,
    ADD COLUMN bank_account_enc bytea,
    ADD COLUMN bank_account_last4 text;
ALTER TABLE public.contractor
    ADD CONSTRAINT contractor_kind_check CHECK ((kind = ANY (ARRAY['labour_supplier'::text, 'individual'::text]))),
    ADD CONSTRAINT contractor_bank_last4_check CHECK (((bank_account_enc IS NULL) = (bank_account_last4 IS NULL)));

CREATE TABLE public.contract_rate (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    contractor_id uuid,
    worker_category_id uuid,
    employee_id uuid,
    basis text NOT NULL,
    rate numeric(14,2) NOT NULL,
    ot_rate numeric(14,2),
    service_charge_pct numeric(5,2) DEFAULT 0 NOT NULL,
    valid daterange NOT NULL,
    note text,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT contract_rate_pkey PRIMARY KEY (id),
    CONSTRAINT contract_rate_basis_check CHECK ((basis = ANY (ARRAY['day'::text, 'hour'::text, 'job'::text]))),
    CONSTRAINT contract_rate_amounts_check CHECK (((rate >= (0)::numeric) AND ((ot_rate IS NULL) OR (ot_rate >= (0)::numeric))
        AND (service_charge_pct >= (0)::numeric) AND (service_charge_pct <= (100)::numeric))),
    CONSTRAINT contract_rate_target_check CHECK (((contractor_id IS NOT NULL) <> (employee_id IS NOT NULL))),
    CONSTRAINT contract_rate_category_check CHECK (((worker_category_id IS NULL) OR (contractor_id IS NOT NULL))),
    CONSTRAINT contract_rate_valid_check CHECK ((NOT isempty(valid) AND NOT lower_inf(valid))),
    CONSTRAINT contract_rate_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT contract_rate_contractor_id_fkey FOREIGN KEY (contractor_id) REFERENCES public.contractor(id),
    CONSTRAINT contract_rate_worker_category_id_fkey FOREIGN KEY (worker_category_id) REFERENCES public.worker_category(id),
    CONSTRAINT contract_rate_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES public.employee(id),
    CONSTRAINT contract_rate_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id)
);
CREATE INDEX contract_rate_contractor_idx ON public.contract_rate USING btree (contractor_id) WHERE (contractor_id IS NOT NULL);
CREATE INDEX contract_rate_employee_idx ON public.contract_rate USING btree (employee_id) WHERE (employee_id IS NOT NULL);
CREATE INDEX contract_rate_company_idx ON public.contract_rate USING btree (company_id);

CREATE TABLE public.contractor_payment (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    payee_kind text DEFAULT 'contractor'::text NOT NULL,
    contractor_id uuid,
    source text DEFAULT 'invoice'::text NOT NULL,
    period_from date NOT NULL,
    period_to date NOT NULL,
    invoice_no text,
    invoice_date date,
    invoice_file_id uuid,
    description text,
    gross numeric(14,2) DEFAULT 0 NOT NULL,
    service_charge numeric(14,2) DEFAULT 0 NOT NULL,
    vat numeric(14,2) DEFAULT 0 NOT NULL,
    tds numeric(14,2) DEFAULT 0 NOT NULL,
    net numeric(14,2) DEFAULT 0 NOT NULL,
    tds_category text,
    tax jsonb DEFAULT '{}'::jsonb NOT NULL,
    status text DEFAULT 'draft'::text NOT NULL,
    workflow_instance_id uuid,
    created_by uuid,
    submitted_by uuid,
    submitted_at timestamp with time zone,
    decided_by uuid,
    decided_at timestamp with time zone,
    decision_note text,
    approval_payload text,
    approval_signature text,
    payment_method text,
    payment_ref text,
    paid_on date,
    paid_by uuid,
    paid_at timestamp with time zone,
    corrects_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT contractor_payment_pkey PRIMARY KEY (id),
    CONSTRAINT contractor_payment_payee_check CHECK ((payee_kind = ANY (ARRAY['contractor'::text, 'direct_workers'::text]))),
    CONSTRAINT contractor_payment_payee_contractor_check CHECK (((payee_kind = 'contractor'::text) = (contractor_id IS NOT NULL))),
    CONSTRAINT contractor_payment_source_check CHECK ((source = ANY (ARRAY['invoice'::text, 'attendance'::text]))),
    CONSTRAINT contractor_payment_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'pending'::text, 'approved'::text,
        'rejected'::text, 'cancelled'::text, 'paid'::text]))),
    CONSTRAINT contractor_payment_method_check CHECK (((payment_method IS NULL) OR (payment_method = ANY (ARRAY['bank'::text,
        'cheque'::text, 'cash'::text])))),
    CONSTRAINT contractor_payment_period_check CHECK ((period_to >= period_from)),
    CONSTRAINT contractor_payment_paid_check CHECK (((status = 'paid'::text) = (paid_at IS NOT NULL))),
    CONSTRAINT contractor_payment_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT contractor_payment_contractor_id_fkey FOREIGN KEY (contractor_id) REFERENCES public.contractor(id),
    CONSTRAINT contractor_payment_invoice_file_id_fkey FOREIGN KEY (invoice_file_id) REFERENCES public.stored_file(id),
    CONSTRAINT contractor_payment_workflow_instance_id_fkey FOREIGN KEY (workflow_instance_id)
        REFERENCES public.workflow_instance(id),
    CONSTRAINT contractor_payment_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id),
    CONSTRAINT contractor_payment_submitted_by_fkey FOREIGN KEY (submitted_by) REFERENCES public.app_user(id),
    CONSTRAINT contractor_payment_decided_by_fkey FOREIGN KEY (decided_by) REFERENCES public.app_user(id),
    CONSTRAINT contractor_payment_paid_by_fkey FOREIGN KEY (paid_by) REFERENCES public.app_user(id),
    CONSTRAINT contractor_payment_corrects_id_fkey FOREIGN KEY (corrects_id) REFERENCES public.contractor_payment(id)
);
CREATE INDEX contractor_payment_company_status_idx ON public.contractor_payment USING btree (company_id, status);
CREATE INDEX contractor_payment_contractor_idx ON public.contractor_payment USING btree (contractor_id)
    WHERE (contractor_id IS NOT NULL);
-- One submitted payment per bill: the same contractor's bill number cannot be paid twice (a draft may repeat one; it
-- cannot be submitted while the other is live). A correction repeats the bill number of the payment it corrects.
CREATE UNIQUE INDEX contractor_payment_invoice_key ON public.contractor_payment USING btree (contractor_id, lower(invoice_no))
    WHERE ((invoice_no IS NOT NULL) AND (corrects_id IS NULL)
        AND (status <> ALL (ARRAY['draft'::text, 'rejected'::text, 'cancelled'::text])));

CREATE TABLE public.contractor_payment_line (
    id uuid DEFAULT uuidv7() NOT NULL,
    payment_id uuid NOT NULL,
    sort_order integer DEFAULT 0 NOT NULL,
    employee_id uuid,
    description text NOT NULL,
    quantity numeric(10,2),
    unit text,
    rate numeric(14,2),
    ot_hours numeric(8,2) DEFAULT 0 NOT NULL,
    ot_rate numeric(14,2),
    amount numeric(14,2) NOT NULL,
    origin text DEFAULT 'manual'::text NOT NULL,
    adjust_reason text,
    CONSTRAINT contractor_payment_line_pkey PRIMARY KEY (id),
    CONSTRAINT contractor_payment_line_origin_check CHECK ((origin = ANY (ARRAY['manual'::text, 'attendance'::text]))),
    CONSTRAINT contractor_payment_line_description_check CHECK ((length(btrim(description)) >= 1)),
    CONSTRAINT contractor_payment_line_payment_id_fkey FOREIGN KEY (payment_id) REFERENCES public.contractor_payment(id)
        ON DELETE CASCADE,
    CONSTRAINT contractor_payment_line_employee_id_fkey FOREIGN KEY (employee_id) REFERENCES public.employee(id)
);
CREATE INDEX contractor_payment_line_payment_idx ON public.contractor_payment_line USING btree (payment_id);
CREATE INDEX contractor_payment_line_employee_idx ON public.contractor_payment_line USING btree (employee_id)
    WHERE (employee_id IS NOT NULL);
"""

REVERSE = """
DROP TABLE public.contractor_payment_line;
DROP TABLE public.contractor_payment;
DROP TABLE public.contract_rate;
ALTER TABLE public.contractor DROP CONSTRAINT contractor_bank_last4_check, DROP CONSTRAINT contractor_kind_check;
ALTER TABLE public.contractor DROP COLUMN bank_account_last4, DROP COLUMN bank_account_enc, DROP COLUMN bank_account_name,
    DROP COLUMN bank_branch, DROP COLUMN bank_name, DROP COLUMN tds_category, DROP COLUMN vat_no, DROP COLUMN vat_registered,
    DROP COLUMN kind;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0038_owner_role'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.AddField(
                    model_name='contractor',
                    name='bank_account_enc',
                    field=models.BinaryField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='contractor',
                    name='bank_account_last4',
                    field=models.TextField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='contractor',
                    name='bank_account_name',
                    field=models.TextField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='contractor',
                    name='bank_branch',
                    field=models.TextField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='contractor',
                    name='bank_name',
                    field=models.TextField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='contractor',
                    name='kind',
                    field=models.TextField(choices=[('labour_supplier', 'Labour supplier'), ('individual', 'Individual contractor')], db_default='labour_supplier'),
                ),
                migrations.AddField(
                    model_name='contractor',
                    name='tds_category',
                    field=models.TextField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='contractor',
                    name='vat_no',
                    field=models.TextField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='contractor',
                    name='vat_registered',
                    field=models.BooleanField(db_default=False),
                ),
                migrations.CreateModel(
                    name='ContractorPayment',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('payee_kind', models.TextField(choices=[('contractor', 'Contractor'), ('direct_workers', 'Direct contract workers')], db_default='contractor')),
                        ('source', models.TextField(choices=[('invoice', 'Bill'), ('attendance', 'Attendance')], db_default='invoice')),
                        ('period_from', models.DateField()),
                        ('period_to', models.DateField()),
                        ('invoice_no', models.TextField(blank=True, null=True)),
                        ('invoice_date', models.DateField(blank=True, null=True)),
                        ('description', models.TextField(blank=True, null=True)),
                        ('gross', models.DecimalField(db_default=0, decimal_places=2, max_digits=14)),
                        ('service_charge', models.DecimalField(db_default=0, decimal_places=2, max_digits=14)),
                        ('vat', models.DecimalField(db_default=0, decimal_places=2, max_digits=14)),
                        ('tds', models.DecimalField(db_default=0, decimal_places=2, max_digits=14)),
                        ('net', models.DecimalField(db_default=0, decimal_places=2, max_digits=14)),
                        ('tds_category', models.TextField(blank=True, null=True)),
                        ('tax', models.JSONField(db_default=models.Value({}, output_field=models.JSONField()))),
                        ('status', models.TextField(choices=[('draft', 'Draft'), ('pending', 'Waiting for approval'), ('approved', 'Approved'), ('rejected', 'Rejected'), ('cancelled', 'Cancelled'), ('paid', 'Paid')], db_default='draft')),
                        ('submitted_at', models.DateTimeField(blank=True, null=True)),
                        ('decided_at', models.DateTimeField(blank=True, null=True)),
                        ('decision_note', models.TextField(blank=True, null=True)),
                        ('approval_payload', models.TextField(blank=True, null=True)),
                        ('approval_signature', models.TextField(blank=True, null=True)),
                        ('payment_method', models.TextField(blank=True, choices=[('bank', 'Bank transfer'), ('cheque', 'Cheque'), ('cash', 'Cash')], null=True)),
                        ('payment_ref', models.TextField(blank=True, null=True)),
                        ('paid_on', models.DateField(blank=True, null=True)),
                        ('paid_at', models.DateTimeField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('updated_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='contractor_payments', to='hajiri.company')),
                        ('contractor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='payments', to='hajiri.contractor')),
                        ('corrects', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='corrections', to='hajiri.contractorpayment')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='contractor_payments_created', to='hajiri.appuser')),
                        ('decided_by', models.ForeignKey(blank=True, db_column='decided_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='contractor_payments_decided', to='hajiri.appuser')),
                        ('invoice_file', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='contractor_payments', to='hajiri.storedfile')),
                        ('paid_by', models.ForeignKey(blank=True, db_column='paid_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='contractor_payments_paid', to='hajiri.appuser')),
                        ('submitted_by', models.ForeignKey(blank=True, db_column='submitted_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='contractor_payments_submitted', to='hajiri.appuser')),
                        ('workflow_instance', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='contractor_payments', to='hajiri.workflowinstance')),
                    ],
                    options={
                        'db_table': 'contractor_payment',
                    },
                ),
                migrations.CreateModel(
                    name='ContractorPaymentLine',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('sort_order', models.IntegerField(db_default=0)),
                        ('description', models.TextField()),
                        ('quantity', models.DecimalField(blank=True, decimal_places=2, max_digits=10, null=True)),
                        ('unit', models.TextField(blank=True, null=True)),
                        ('rate', models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                        ('ot_hours', models.DecimalField(db_default=0, decimal_places=2, max_digits=8)),
                        ('ot_rate', models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                        ('amount', models.DecimalField(decimal_places=2, max_digits=14)),
                        ('origin', models.TextField(choices=[('manual', 'Entered'), ('attendance', 'From attendance')], db_default='manual')),
                        ('adjust_reason', models.TextField(blank=True, null=True)),
                        ('employee', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='contractor_payment_lines', to='hajiri.employee')),
                        ('payment', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='lines', to='hajiri.contractorpayment')),
                    ],
                    options={
                        'db_table': 'contractor_payment_line',
                    },
                ),
                migrations.CreateModel(
                    name='ContractRate',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('basis', models.TextField(choices=[('day', 'Per day'), ('hour', 'Per hour'), ('job', 'Per job')])),
                        ('rate', models.DecimalField(decimal_places=2, max_digits=14)),
                        ('ot_rate', models.DecimalField(blank=True, decimal_places=2, max_digits=14, null=True)),
                        ('service_charge_pct', models.DecimalField(db_default=0, decimal_places=2, max_digits=5)),
                        ('valid', django.contrib.postgres.fields.ranges.DateRangeField()),
                        ('note', models.TextField(blank=True, null=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='contract_rates', to='hajiri.company')),
                        ('contractor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='rates', to='hajiri.contractor')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='contract_rates_created', to='hajiri.appuser')),
                        ('employee', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='contract_rates', to='hajiri.employee')),
                        ('worker_category', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='contract_rates', to='hajiri.workercategory')),
                    ],
                    options={
                        'db_table': 'contract_rate',
                    },
                ),
            ],
        ),
    ]
