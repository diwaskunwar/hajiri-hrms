"""
Finance (hajiri/finance): payroll and contractor money leaving Hajiri.

* gl_account, gl_mapping: each company's chart of accounts and which account each salary component (or fixed key:
  NET_PAY, BANK, CONTRACTOR_*) posts to.
* journal_entry, journal_line: vouchers made from locked pay runs, their payment, contractor bills and their payment;
  one live voucher per source (a partial unique index), exported to Tally or CSV.
* bank_file_format: a bank's bulk-salary file layout, set up by HR to match the bank's template.
* bank_file gains maker-checker columns (status, approver, totals, issues); its content is encrypted from now on.
* statutory_deposit: TDS, SSF, PF and CIT deposited for a BS month.

Add-only. Reversible.
"""
import django.db.models.deletion
import django.db.models.functions.datetime
from django.db import migrations, models

FORWARD = """
ALTER TABLE public.bank_file
    ADD COLUMN status text DEFAULT 'pending'::text NOT NULL,
    ADD COLUMN row_count integer DEFAULT 0 NOT NULL,
    ADD COLUMN total numeric(16,2) DEFAULT 0 NOT NULL,
    ADD COLUMN issues jsonb DEFAULT '[]'::jsonb NOT NULL,
    ADD COLUMN approved_by uuid,
    ADD COLUMN approved_at timestamp with time zone;
ALTER TABLE public.bank_file
    ADD CONSTRAINT bank_file_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'approved'::text, 'void'::text]))),
    ADD CONSTRAINT bank_file_approval_check CHECK (((status = 'approved'::text) = (approved_at IS NOT NULL))),
    ADD CONSTRAINT bank_file_four_eyes_check CHECK (((approved_by IS NULL) OR (created_by IS NULL) OR (approved_by <> created_by))),
    ADD CONSTRAINT bank_file_approved_by_fkey FOREIGN KEY (approved_by) REFERENCES public.app_user(id);

CREATE TABLE public.gl_account (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    type text NOT NULL,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT gl_account_pkey PRIMARY KEY (id),
    CONSTRAINT gl_account_company_code_key UNIQUE (company_id, code),
    CONSTRAINT gl_account_type_check CHECK ((type = ANY (ARRAY['asset'::text, 'liability'::text, 'expense'::text, 'income'::text, 'equity'::text]))),
    CONSTRAINT gl_account_code_check CHECK (((length(code) >= 1) AND (length(code) <= 40))),
    CONSTRAINT gl_account_name_check CHECK (((length(name) >= 1) AND (length(name) <= 120))),
    CONSTRAINT gl_account_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id)
);

CREATE TABLE public.gl_mapping (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    key text NOT NULL,
    role text NOT NULL,
    account_id uuid NOT NULL,
    CONSTRAINT gl_mapping_pkey PRIMARY KEY (id),
    CONSTRAINT gl_mapping_company_key_role_key UNIQUE (company_id, key, role),
    CONSTRAINT gl_mapping_role_check CHECK ((role = ANY (ARRAY['expense'::text, 'liability'::text, 'asset'::text]))),
    CONSTRAINT gl_mapping_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT gl_mapping_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.gl_account(id)
);

CREATE TABLE public.journal_entry (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    number text NOT NULL,
    source_kind text NOT NULL,
    source_id uuid NOT NULL,
    entry_date date NOT NULL,
    narration text NOT NULL,
    total numeric(16,2) NOT NULL,
    status text DEFAULT 'draft'::text NOT NULL,
    created_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    exported_at timestamp with time zone,
    exported_by uuid,
    void_reason text,
    CONSTRAINT journal_entry_pkey PRIMARY KEY (id),
    CONSTRAINT journal_entry_company_number_key UNIQUE (company_id, number),
    CONSTRAINT journal_entry_source_check CHECK ((source_kind = ANY (ARRAY['payroll_accrual'::text, 'payroll_payment'::text, 'contractor_bill'::text, 'contractor_payment'::text]))),
    CONSTRAINT journal_entry_status_check CHECK ((status = ANY (ARRAY['draft'::text, 'exported'::text, 'void'::text]))),
    CONSTRAINT journal_entry_void_check CHECK (((status = 'void'::text) = (void_reason IS NOT NULL))),
    CONSTRAINT journal_entry_total_check CHECK ((total >= (0)::numeric)),
    CONSTRAINT journal_entry_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT journal_entry_created_by_fkey FOREIGN KEY (created_by) REFERENCES public.app_user(id),
    CONSTRAINT journal_entry_exported_by_fkey FOREIGN KEY (exported_by) REFERENCES public.app_user(id)
);
CREATE UNIQUE INDEX journal_entry_live_source_key ON public.journal_entry USING btree (company_id, source_kind, source_id)
    WHERE (status <> 'void'::text);
CREATE INDEX journal_entry_company_date_idx ON public.journal_entry USING btree (company_id, entry_date DESC);

CREATE TABLE public.journal_line (
    id uuid DEFAULT uuidv7() NOT NULL,
    entry_id uuid NOT NULL,
    account_id uuid NOT NULL,
    cost_centre_id uuid,
    debit numeric(16,2) DEFAULT 0 NOT NULL,
    credit numeric(16,2) DEFAULT 0 NOT NULL,
    memo text,
    sort_order integer DEFAULT 0 NOT NULL,
    CONSTRAINT journal_line_pkey PRIMARY KEY (id),
    CONSTRAINT journal_line_side_check CHECK (((debit >= (0)::numeric) AND (credit >= (0)::numeric) AND ((debit = (0)::numeric) OR (credit = (0)::numeric)))),
    CONSTRAINT journal_line_entry_id_fkey FOREIGN KEY (entry_id) REFERENCES public.journal_entry(id) ON DELETE CASCADE,
    CONSTRAINT journal_line_account_id_fkey FOREIGN KEY (account_id) REFERENCES public.gl_account(id),
    CONSTRAINT journal_line_cost_centre_id_fkey FOREIGN KEY (cost_centre_id) REFERENCES public.cost_centre(id)
);
CREATE INDEX journal_line_entry_idx ON public.journal_line USING btree (entry_id);

CREATE TABLE public.bank_file_format (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    code text NOT NULL,
    name text NOT NULL,
    columns jsonb NOT NULL,
    delimiter text DEFAULT ','::text NOT NULL,
    header boolean DEFAULT true NOT NULL,
    active boolean DEFAULT true NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT bank_file_format_pkey PRIMARY KEY (id),
    CONSTRAINT bank_file_format_company_code_key UNIQUE (company_id, code),
    CONSTRAINT bank_file_format_columns_check CHECK (((jsonb_typeof(columns) = 'array'::text) AND (jsonb_array_length(columns) >= 1))),
    CONSTRAINT bank_file_format_delimiter_check CHECK ((delimiter = ANY (ARRAY[','::text, ';'::text, '|'::text, chr(9)]))),
    CONSTRAINT bank_file_format_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id)
);

CREATE TABLE public.statutory_deposit (
    id uuid DEFAULT uuidv7() NOT NULL,
    company_id uuid NOT NULL,
    bs_year smallint NOT NULL,
    bs_month smallint NOT NULL,
    kind text NOT NULL,
    amount numeric(16,2) NOT NULL,
    deposited_on date NOT NULL,
    reference text NOT NULL,
    recorded_by uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT statutory_deposit_pkey PRIMARY KEY (id),
    CONSTRAINT statutory_deposit_kind_check CHECK ((kind = ANY (ARRAY['tds'::text, 'ssf'::text, 'pf'::text, 'cit'::text]))),
    CONSTRAINT statutory_deposit_month_check CHECK (((bs_month >= 1) AND (bs_month <= 12))),
    CONSTRAINT statutory_deposit_amount_check CHECK ((amount > (0)::numeric)),
    CONSTRAINT statutory_deposit_reference_check CHECK (((length(reference) >= 1) AND (length(reference) <= 120))),
    CONSTRAINT statutory_deposit_company_id_fkey FOREIGN KEY (company_id) REFERENCES public.company(id),
    CONSTRAINT statutory_deposit_recorded_by_fkey FOREIGN KEY (recorded_by) REFERENCES public.app_user(id)
);
CREATE INDEX statutory_deposit_month_idx ON public.statutory_deposit USING btree (company_id, bs_year, bs_month);
"""

REVERSE = """
DROP TABLE public.statutory_deposit;
DROP TABLE public.bank_file_format;
DROP TABLE public.journal_line;
DROP TABLE public.journal_entry;
DROP TABLE public.gl_mapping;
DROP TABLE public.gl_account;
ALTER TABLE public.bank_file DROP CONSTRAINT bank_file_approved_by_fkey, DROP CONSTRAINT bank_file_four_eyes_check,
    DROP CONSTRAINT bank_file_approval_check, DROP CONSTRAINT bank_file_status_check;
ALTER TABLE public.bank_file DROP COLUMN approved_at, DROP COLUMN approved_by, DROP COLUMN issues, DROP COLUMN total,
    DROP COLUMN row_count, DROP COLUMN status;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('hajiri', '0044_saved_signature'),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[migrations.RunSQL(FORWARD, REVERSE)],
            state_operations=[
                migrations.AddField(
                    model_name='bankfile',
                    name='approved_at',
                    field=models.DateTimeField(blank=True, null=True),
                ),
                migrations.AddField(
                    model_name='bankfile',
                    name='approved_by',
                    field=models.ForeignKey(blank=True, db_column='approved_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='bank_files_as_approved_by', to='hajiri.appuser'),
                ),
                migrations.AddField(
                    model_name='bankfile',
                    name='issues',
                    field=models.JSONField(db_default=models.Value([], output_field=models.JSONField())),
                ),
                migrations.AddField(
                    model_name='bankfile',
                    name='row_count',
                    field=models.IntegerField(db_default=0),
                ),
                migrations.AddField(
                    model_name='bankfile',
                    name='status',
                    field=models.TextField(db_default='pending'),
                ),
                migrations.AddField(
                    model_name='bankfile',
                    name='total',
                    field=models.DecimalField(db_default=0, decimal_places=2, max_digits=16),
                ),
                migrations.CreateModel(
                    name='GlAccount',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('code', models.TextField()),
                        ('name', models.TextField()),
                        ('type', models.TextField(choices=[('asset', 'Asset'), ('liability', 'Liability'), ('expense', 'Expense'), ('income', 'Income'), ('equity', 'Equity')])),
                        ('active', models.BooleanField(db_default=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='gl_accounts', to='hajiri.company')),
                    ],
                    options={
                        'db_table': 'gl_account',
                        'unique_together': {('company', 'code')},
                    },
                ),
                migrations.CreateModel(
                    name='JournalEntry',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('number', models.TextField()),
                        ('source_kind', models.TextField(choices=[('payroll_accrual', 'Payroll'), ('payroll_payment', 'Salary payment'), ('contractor_bill', 'Contractor bill'), ('contractor_payment', 'Contractor payment')])),
                        ('source_id', models.UUIDField()),
                        ('entry_date', models.DateField()),
                        ('narration', models.TextField()),
                        ('total', models.DecimalField(decimal_places=2, max_digits=16)),
                        ('status', models.TextField(choices=[('draft', 'Ready to export'), ('exported', 'Exported'), ('void', 'Voided')], db_default='draft')),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('exported_at', models.DateTimeField(blank=True, null=True)),
                        ('void_reason', models.TextField(blank=True, null=True)),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='journal_entries', to='hajiri.company')),
                        ('created_by', models.ForeignKey(blank=True, db_column='created_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='journal_entries_created', to='hajiri.appuser')),
                        ('exported_by', models.ForeignKey(blank=True, db_column='exported_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='journal_entries_exported', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'journal_entry',
                    },
                ),
                migrations.CreateModel(
                    name='JournalLine',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('debit', models.DecimalField(db_default=0, decimal_places=2, max_digits=16)),
                        ('credit', models.DecimalField(db_default=0, decimal_places=2, max_digits=16)),
                        ('memo', models.TextField(blank=True, null=True)),
                        ('sort_order', models.IntegerField(db_default=0)),
                        ('account', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='journal_lines', to='hajiri.glaccount')),
                        ('cost_centre', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='journal_lines', to='hajiri.costcentre')),
                        ('entry', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='lines', to='hajiri.journalentry')),
                    ],
                    options={
                        'db_table': 'journal_line',
                    },
                ),
                migrations.CreateModel(
                    name='StatutoryDeposit',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('bs_year', models.SmallIntegerField()),
                        ('bs_month', models.SmallIntegerField()),
                        ('kind', models.TextField(choices=[('tds', 'TDS'), ('ssf', 'SSF'), ('pf', 'Provident fund'), ('cit', 'CIT')])),
                        ('amount', models.DecimalField(decimal_places=2, max_digits=16)),
                        ('deposited_on', models.DateField()),
                        ('reference', models.TextField()),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='statutory_deposits', to='hajiri.company')),
                        ('recorded_by', models.ForeignKey(blank=True, db_column='recorded_by', null=True, on_delete=django.db.models.deletion.DO_NOTHING, related_name='statutory_deposits', to='hajiri.appuser')),
                    ],
                    options={
                        'db_table': 'statutory_deposit',
                    },
                ),
                migrations.CreateModel(
                    name='BankFileFormat',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('code', models.TextField()),
                        ('name', models.TextField()),
                        ('columns', models.JSONField()),
                        ('delimiter', models.TextField(db_default=',')),
                        ('header', models.BooleanField(db_default=True)),
                        ('active', models.BooleanField(db_default=True)),
                        ('created_at', models.DateTimeField(db_default=django.db.models.functions.datetime.Now())),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='bank_file_formats', to='hajiri.company')),
                    ],
                    options={
                        'db_table': 'bank_file_format',
                        'unique_together': {('company', 'code')},
                    },
                ),
                migrations.CreateModel(
                    name='GlMapping',
                    fields=[
                        ('id', models.UUIDField(db_default=models.Func(function='uuidv7', output_field=models.UUIDField()), primary_key=True, serialize=False)),
                        ('key', models.TextField()),
                        ('role', models.TextField(choices=[('expense', 'Expense (debit)'), ('liability', 'Liability (credit)'), ('asset', 'Asset')])),
                        ('account', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='mappings', to='hajiri.glaccount')),
                        ('company', models.ForeignKey(on_delete=django.db.models.deletion.DO_NOTHING, related_name='gl_mappings', to='hajiri.company')),
                    ],
                    options={
                        'db_table': 'gl_mapping',
                        'unique_together': {('company', 'key', 'role')},
                    },
                ),
            ],
        ),
    ]
