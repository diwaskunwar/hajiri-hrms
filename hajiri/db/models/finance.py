"""Finance tables (hajiri/finance): chart of accounts, posting map, journals, bank file layouts and statutory deposits.
Migration 0045_finance creates them in SQL with their checks; it also adds the approval columns to bank_file.

Foreign keys use DO_NOTHING: the database enforces ON DELETE itself.
"""
from django.db import models
from django.db.models.functions import Now

from .base import CompanyQuerySet

_UUID7 = models.Func(function='uuidv7', output_field=models.UUIDField())


class GlAccount(models.Model):
    """An account of the company's chart of accounts, named as in its accounting software (Tally ledgers match by
    name, so the name is what an import looks up)."""

    class Type(models.TextChoices):
        ASSET = 'asset', 'Asset'
        LIABILITY = 'liability', 'Liability'
        EXPENSE = 'expense', 'Expense'
        INCOME = 'income', 'Income'
        EQUITY = 'equity', 'Equity'

    id = models.UUIDField(primary_key=True, db_default=_UUID7)
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='gl_accounts')
    code = models.TextField()
    name = models.TextField()
    type = models.TextField(choices=Type)
    active = models.BooleanField(db_default=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'gl_account'
        unique_together = (('company', 'code'),)

    def __str__(self):
        return f'{self.code} {self.name}'


class GlMapping(models.Model):
    """Which account a posting key goes to: a salary component code (BASIC, TDS, SSF_ER...), a wildcard for a line type
    (*earning, *deduction, *employer_contribution) or a fixed key (NET_PAY, BANK, CONTRACTOR_EXPENSE, ...). An employer
    contribution has two roles: the expense it is and the liability it creates."""

    class Role(models.TextChoices):
        EXPENSE = 'expense', 'Expense (debit)'
        LIABILITY = 'liability', 'Liability (credit)'
        ASSET = 'asset', 'Asset'

    id = models.UUIDField(primary_key=True, db_default=_UUID7)
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='gl_mappings')
    key = models.TextField()
    role = models.TextField(choices=Role)
    account = models.ForeignKey('GlAccount', models.DO_NOTHING, related_name='mappings')

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'gl_mapping'
        unique_together = (('company', 'key', 'role'),)

    def __str__(self):
        return f'{self.key}/{self.role}'


class JournalEntry(models.Model):
    """One voucher made from a source record (a locked pay run, its payment, a contractor bill or its payment). At most
    one live voucher per source: a voided one may be generated again."""

    class Source(models.TextChoices):
        PAYROLL_ACCRUAL = 'payroll_accrual', 'Payroll'
        PAYROLL_PAYMENT = 'payroll_payment', 'Salary payment'
        CONTRACTOR_BILL = 'contractor_bill', 'Contractor bill'
        CONTRACTOR_PAYMENT = 'contractor_payment', 'Contractor payment'

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Ready to export'
        EXPORTED = 'exported', 'Exported'
        VOID = 'void', 'Voided'

    id = models.UUIDField(primary_key=True, db_default=_UUID7)
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='journal_entries')
    number = models.TextField()
    source_kind = models.TextField(choices=Source)
    source_id = models.UUIDField()
    entry_date = models.DateField()
    narration = models.TextField()
    total = models.DecimalField(max_digits=16, decimal_places=2)
    status = models.TextField(choices=Status, db_default='draft')
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='journal_entries_created',
                                   db_column='created_by', blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    exported_at = models.DateTimeField(blank=True, null=True)
    exported_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='journal_entries_exported',
                                    db_column='exported_by', blank=True, null=True)
    void_reason = models.TextField(blank=True, null=True)

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'journal_entry'

    def __str__(self):
        return f'{self.number} {self.narration}'


class JournalLine(models.Model):
    id = models.UUIDField(primary_key=True, db_default=_UUID7)
    entry = models.ForeignKey('JournalEntry', models.DO_NOTHING, related_name='lines')
    account = models.ForeignKey('GlAccount', models.DO_NOTHING, related_name='journal_lines')
    cost_centre = models.ForeignKey('hajiri.CostCentre', models.DO_NOTHING, related_name='journal_lines', blank=True,
                                    null=True)
    debit = models.DecimalField(max_digits=16, decimal_places=2, db_default=0)
    credit = models.DecimalField(max_digits=16, decimal_places=2, db_default=0)
    memo = models.TextField(blank=True, null=True)
    sort_order = models.IntegerField(db_default=0)

    company_scope = 'entry__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'journal_line'

    def __str__(self):
        return f'{self.account_id} {self.debit}/{self.credit}'


class BankFileFormat(models.Model):
    """A bank's bulk-salary file layout: the columns in order (each a header and a field), the delimiter, whether a
    header row is written. Matched to the bank's own template by HR; nothing here assumes a bank's layout."""
    id = models.UUIDField(primary_key=True, db_default=_UUID7)
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='bank_file_formats')
    code = models.TextField()
    name = models.TextField()
    columns = models.JSONField()
    delimiter = models.TextField(db_default=',')
    header = models.BooleanField(db_default=True)
    active = models.BooleanField(db_default=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'bank_file_format'
        unique_together = (('company', 'code'),)

    def __str__(self):
        return str(self.name)


class StatutoryDeposit(models.Model):
    """A deposit of withheld or contributed money for a BS month: TDS to the tax office, SSF, PF or CIT to its fund."""

    class Kind(models.TextChoices):
        TDS = 'tds', 'TDS'
        SSF = 'ssf', 'SSF'
        PF = 'pf', 'Provident fund'
        CIT = 'cit', 'CIT'

    id = models.UUIDField(primary_key=True, db_default=_UUID7)
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='statutory_deposits')
    bs_year = models.SmallIntegerField()
    bs_month = models.SmallIntegerField()
    kind = models.TextField(choices=Kind)
    amount = models.DecimalField(max_digits=16, decimal_places=2)
    deposited_on = models.DateField()
    reference = models.TextField()
    recorded_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='statutory_deposits',
                                    db_column='recorded_by', blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'statutory_deposit'

    def __str__(self):
        return f'{self.kind} {self.bs_year}-{self.bs_month}'
