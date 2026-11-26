"""Contractor payments (hajiri/contractors): agreed rates, and the bills and wage sheets paid outside payroll.

Written by hand (not generated): the tables are created by migration 0039 with raw SQL, as the other tables are.
Foreign keys use DO_NOTHING: the database enforces ON DELETE itself.
"""
from django.contrib.postgres.fields import DateRangeField
from django.db import models
from django.db.models.functions import Now

from .base import CompanyQuerySet


class ContractRate(models.Model):
    """What the company agreed to pay, from a date: for a contractor (optionally only for one worker category of its
    workers), for one worker, or for a worker category of the contract workers the company pays itself. The most
    specific rate in force on a day applies (hajiri/contractors/rates.py)."""

    class Basis(models.TextChoices):
        DAY = 'day', 'Per day'
        HOUR = 'hour', 'Per hour'
        JOB = 'job', 'Per job'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='contract_rates')
    contractor = models.ForeignKey('hajiri.Contractor', models.DO_NOTHING, related_name='rates', blank=True, null=True)
    worker_category = models.ForeignKey('hajiri.WorkerCategory', models.DO_NOTHING, related_name='contract_rates',
                                        blank=True, null=True)
    employee = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='contract_rates', blank=True, null=True)
    basis = models.TextField(choices=Basis)
    rate = models.DecimalField(max_digits=14, decimal_places=2)
    ot_rate = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    service_charge_pct = models.DecimalField(max_digits=5, decimal_places=2, db_default=0)
    valid = DateRangeField()
    note = models.TextField(blank=True, null=True)
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='contract_rates_created',
                                   db_column='created_by', blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'contract_rate'

    def __str__(self):
        return f'ContractRate {self.id}'


class ContractorPayment(models.Model):
    """One bill or wage sheet paid outside payroll. Draft -> pending (a second person approves it in Approvals) ->
    approved (frozen, signed) -> paid. A correction is a new payment that names the one it corrects."""

    class PayeeKind(models.TextChoices):
        CONTRACTOR = 'contractor', 'Contractor'
        DIRECT_WORKERS = 'direct_workers', 'Direct contract workers'

    class Source(models.TextChoices):
        INVOICE = 'invoice', 'Bill'
        ATTENDANCE = 'attendance', 'Attendance'

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        PENDING = 'pending', 'Waiting for approval'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'
        CANCELLED = 'cancelled', 'Cancelled'
        PAID = 'paid', 'Paid'

    class Method(models.TextChoices):
        BANK = 'bank', 'Bank transfer'
        CHEQUE = 'cheque', 'Cheque'
        CASH = 'cash', 'Cash'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='contractor_payments')
    payee_kind = models.TextField(choices=PayeeKind, db_default='contractor')
    contractor = models.ForeignKey('hajiri.Contractor', models.DO_NOTHING, related_name='payments', blank=True, null=True)
    source = models.TextField(choices=Source, db_default='invoice')
    period_from = models.DateField()
    period_to = models.DateField()
    invoice_no = models.TextField(blank=True, null=True)
    invoice_date = models.DateField(blank=True, null=True)
    invoice_file = models.ForeignKey('hajiri.StoredFile', models.DO_NOTHING, related_name='contractor_payments',
                                     blank=True, null=True)
    description = models.TextField(blank=True, null=True)
    gross = models.DecimalField(max_digits=14, decimal_places=2, db_default=0)
    service_charge = models.DecimalField(max_digits=14, decimal_places=2, db_default=0)
    vat = models.DecimalField(max_digits=14, decimal_places=2, db_default=0)
    tds = models.DecimalField(max_digits=14, decimal_places=2, db_default=0)
    net = models.DecimalField(max_digits=14, decimal_places=2, db_default=0)
    tds_category = models.TextField(blank=True, null=True)
    tax = models.JSONField(db_default=models.Value({}, output_field=models.JSONField()))
    status = models.TextField(choices=Status, db_default='draft')
    workflow_instance = models.ForeignKey('hajiri.WorkflowInstance', models.DO_NOTHING, related_name='contractor_payments',
                                          blank=True, null=True)
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='contractor_payments_created',
                                   db_column='created_by', blank=True, null=True)
    submitted_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='contractor_payments_submitted',
                                     db_column='submitted_by', blank=True, null=True)
    submitted_at = models.DateTimeField(blank=True, null=True)
    decided_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='contractor_payments_decided',
                                   db_column='decided_by', blank=True, null=True)
    decided_at = models.DateTimeField(blank=True, null=True)
    decision_note = models.TextField(blank=True, null=True)
    approval_payload = models.TextField(blank=True, null=True)
    approval_signature = models.TextField(blank=True, null=True)
    payment_method = models.TextField(choices=Method, blank=True, null=True)
    payment_ref = models.TextField(blank=True, null=True)
    paid_on = models.DateField(blank=True, null=True)
    paid_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='contractor_payments_paid',
                                db_column='paid_by', blank=True, null=True)
    paid_at = models.DateTimeField(blank=True, null=True)
    corrects = models.ForeignKey('self', models.DO_NOTHING, related_name='corrections', blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'contractor_payment'

    def __str__(self):
        return f'ContractorPayment {self.id}'


class ContractorPaymentLine(models.Model):
    """One line of a payment: work by one worker (days, hours and overtime at a rate) or an item from the bill."""

    class Origin(models.TextChoices):
        MANUAL = 'manual', 'Entered'
        ATTENDANCE = 'attendance', 'From attendance'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    payment = models.ForeignKey(ContractorPayment, models.DO_NOTHING, related_name='lines')
    sort_order = models.IntegerField(db_default=0)
    employee = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='contractor_payment_lines',
                                 blank=True, null=True)
    description = models.TextField()
    quantity = models.DecimalField(max_digits=10, decimal_places=2, blank=True, null=True)
    unit = models.TextField(blank=True, null=True)
    rate = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    ot_hours = models.DecimalField(max_digits=8, decimal_places=2, db_default=0)
    ot_rate = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    origin = models.TextField(choices=Origin, db_default='manual')
    adjust_reason = models.TextField(blank=True, null=True)

    company_scope = 'payment__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'contractor_payment_line'

    def __str__(self):
        return f'ContractorPaymentLine {self.id}'
