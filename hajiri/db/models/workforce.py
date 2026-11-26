"""Industrial workforce tables: cost centres, worker categories, labour suppliers
(contractors), rotation patterns and crews, shop-floor credentials and allowance rules.

Written by hand (not generated): the tables are created by the migrations 0017 onwards with raw SQL, as the other
tables are. Foreign keys use DO_NOTHING: the database enforces ON DELETE itself.
"""
from django.contrib.postgres.fields import ArrayField, DateRangeField
from django.db import models
from django.db.models.functions import Now

from .base import CompanyQuerySet


class CostCentre(models.Model):
    """A company's cost centre (a plant, a line, a service department...). Org units carry a default one and the dated
    employee assignment may name its own; payroll totals labour cost by the one in force (workforce/placement.py)."""
    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='cost_centres')
    code = models.TextField()
    name_en = models.TextField()
    name_ne = models.TextField(blank=True, null=True)
    parent = models.ForeignKey('self', models.DO_NOTHING, related_name='children', blank=True, null=True)
    active = models.BooleanField(db_default=True)
    note = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'cost_centre'
        unique_together = (('company', 'code'),)

    def __str__(self):
        return f'{self.code} {self.name_en}'


class WorkerCategory(models.Model):
    """A company-defined worker category (permanent, temporary, casual, trainee, apprentice, substitute...). Named on
    the dated employee assignment (worker_category_id); its settings drive payroll eligibility, overtime eligibility
    and which leave types apply. Every setting is the company's own configuration, not a statutory rule."""
    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='worker_categories')
    code = models.TextField()
    name_en = models.TextField()
    name_ne = models.TextField(blank=True, null=True)
    description = models.TextField(blank=True, null=True)
    # False: people of this category are left out of payroll runs (paid some other way).
    payroll_eligible = models.BooleanField(db_default=True)
    # None: the employee's own overtime flag applies; True or False overrides it for the category.
    ot_eligible = models.BooleanField(blank=True, null=True)
    # None: every leave type applies; a list: only the leave types with these codes.
    leave_codes = ArrayField(models.TextField(), blank=True, null=True)
    active = models.BooleanField(db_default=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'worker_category'
        unique_together = (('company', 'code'),)

    def __str__(self):
        return f'{self.code} {self.name_en}'


class Contractor(models.Model):
    """Someone the company pays outside payroll (hajiri/contractors): a labour supplier whose workers work at the
    company (engagement_type 'contract_labour' on the assignment; they are not paid through the company's payroll
    unless `payroll_included` is set), or an individual contractor (a consultant, a tradesperson) who has no workers
    here. The bank account is encrypted (AAD contractor:<id>:bank) with its last four digits in clear."""

    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        INACTIVE = 'inactive', 'Inactive'

    class Kind(models.TextChoices):
        LABOUR_SUPPLIER = 'labour_supplier', 'Labour supplier'
        INDIVIDUAL = 'individual', 'Individual contractor'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='contractors')
    code = models.TextField()
    name = models.TextField()
    pan = models.TextField(blank=True, null=True)
    licence_no = models.TextField(blank=True, null=True)
    licence_valid_from = models.DateField(blank=True, null=True)
    licence_valid_to = models.DateField(blank=True, null=True)
    contact_name = models.TextField(blank=True, null=True)
    phone = models.TextField(blank=True, null=True)
    email = models.TextField(blank=True, null=True)
    address = models.TextField(blank=True, null=True)
    payroll_included = models.BooleanField(db_default=False)
    status = models.TextField(choices=Status, db_default='active')
    note = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    kind = models.TextField(choices=Kind, db_default='labour_supplier')
    vat_registered = models.BooleanField(db_default=False)
    vat_no = models.TextField(blank=True, null=True)
    tds_category = models.TextField(blank=True, null=True)
    bank_name = models.TextField(blank=True, null=True)
    bank_branch = models.TextField(blank=True, null=True)
    bank_account_name = models.TextField(blank=True, null=True)
    bank_account_enc = models.BinaryField(blank=True, null=True)
    bank_account_last4 = models.TextField(blank=True, null=True)

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'contractor'
        unique_together = (('company', 'code'),)

    def __str__(self):
        return f'{self.code} {self.name}'


class ShiftPattern(models.Model):
    """A rotation: a cycle of `cycle_days` days, each a shift or off (shift_pattern_day). Crews follow it from their
    anchor date; applying a crew's pattern to a date range writes roster rows (workforce/rotation.py)."""
    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='shift_patterns')
    code = models.TextField()
    name = models.TextField()
    description = models.TextField(blank=True, null=True)
    cycle_days = models.SmallIntegerField()
    active = models.BooleanField(db_default=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'shift_pattern'
        unique_together = (('company', 'code'),)

    def __str__(self):
        return f'{self.code} {self.name}'


class ShiftPatternDay(models.Model):
    """Day `day_index` (0-based) of a pattern's cycle: a shift, or off when shift is empty."""
    pk = models.CompositePrimaryKey('pattern_id', 'day_index')
    pattern = models.ForeignKey(ShiftPattern, models.DO_NOTHING, related_name='days')
    day_index = models.SmallIntegerField()
    shift = models.ForeignKey('hajiri.Shift', models.DO_NOTHING, related_name='pattern_days', blank=True, null=True)

    company_scope = 'pattern__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'shift_pattern_day'

    def __str__(self):
        return f'ShiftPatternDay {self.pk}'


class Crew(models.Model):
    """A group of people who work the same rotation together. On `anchor_date` the crew is on day 0 of its pattern;
    crews of a 3- or 4-crew operation share a pattern with anchors a few days apart."""
    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='crews')
    code = models.TextField()
    name = models.TextField()
    pattern = models.ForeignKey(ShiftPattern, models.DO_NOTHING, related_name='crews')
    anchor_date = models.DateField()
    branch = models.ForeignKey('hajiri.Branch', models.DO_NOTHING, related_name='crews', blank=True, null=True)
    org_unit = models.ForeignKey('hajiri.OrgUnit', models.DO_NOTHING, related_name='crews', blank=True, null=True)
    active = models.BooleanField(db_default=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'crew'
        unique_together = (('company', 'code'),)

    def __str__(self):
        return f'{self.code} {self.name}'


class CrewMember(models.Model):
    """Who is in a crew when: one crew per person at a time (WITHOUT OVERLAPS key)."""
    pk = models.CompositePrimaryKey('employee_id', 'valid')
    employee = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='crew_memberships')
    valid = DateRangeField()
    crew = models.ForeignKey(Crew, models.DO_NOTHING, related_name='members')

    company_scope = 'crew__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'crew_member'

    def __str__(self):
        return f'CrewMember {self.pk}'


class BranchDeviceUser(models.Model):
    """A terminal user number (PIN) that holds on every terminal of a branch, dated. The terminal's own mapping
    (device_user_map) wins; the gateway falls back to this one (gateway/store.py). Not a secret: the number the
    terminal shows for the user."""
    pk = models.CompositePrimaryKey('branch_id', 'device_user_pin', 'valid')
    branch = models.ForeignKey('hajiri.Branch', models.DO_NOTHING, related_name='device_users')
    device_user_pin = models.TextField()
    valid = DateRangeField()
    employee = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='branch_device_users')
    created_at = models.DateTimeField(db_default=Now())
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, db_column='created_by', related_name='+',
                                   blank=True, null=True)

    company_scope = 'branch__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'branch_device_user'

    def __str__(self):
        return f'BranchDeviceUser {self.pk}'


class EmployeeBadge(models.Model):
    """A printed kiosk badge (workforce/shopfloor.py): a random selector that finds it (its printed number) and a random
    secret kept only as a password hash."""
    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='badges')
    employee = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='badges')
    selector = models.TextField(unique=True)
    secret_hash = models.TextField()
    issued_at = models.DateTimeField(db_default=Now())
    issued_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, db_column='issued_by', related_name='+', blank=True,
                                  null=True)
    revoked_at = models.DateTimeField(blank=True, null=True)
    revoked_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, db_column='revoked_by', related_name='+', blank=True,
                                   null=True)

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'employee_badge'

    def __str__(self):
        return f'Badge {self.selector[:4]}-{self.selector[4:]}'


class SignInPin(models.Model):
    """An HR-issued PIN for signing in with the employee code (employee-only accounts); a password hash only."""
    user = models.OneToOneField('hajiri.AppUser', models.DO_NOTHING, primary_key=True, related_name='sign_in_pin')
    pin_hash = models.TextField()
    failed_count = models.IntegerField(db_default=0)
    issued_at = models.DateTimeField(db_default=Now())
    issued_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, db_column='issued_by', related_name='+', blank=True,
                                  null=True)
    retired_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        db_table = 'sign_in_pin'

    def __str__(self):
        return f'SignInPin {self.user_id}'


class AllowanceRule(models.Model):
    """A shift or night allowance: the company's own amounts or rates, dated, paid as
    the payslip line `code` (workforce/allowances.py)."""
    class Kind(models.TextChoices):
        SHIFT = 'shift', 'Shift allowance'
        NIGHT = 'night', 'Night allowance'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='allowance_rules')
    code = models.TextField()
    name = models.TextField()
    kind = models.TextField(choices=Kind)
    shift_ids = ArrayField(models.UUIDField(), db_default=[])
    category_ids = ArrayField(models.UUIDField(), db_default=[])
    amount = models.DecimalField(max_digits=12, decimal_places=2, blank=True, null=True)
    rate = models.DecimalField(max_digits=8, decimal_places=4, blank=True, null=True)
    taxable = models.BooleanField(db_default=True)
    valid = DateRangeField()
    note = models.TextField(blank=True, null=True)
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, db_column='created_by', related_name='+', blank=True,
                                   null=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'allowance_rule'

    def __str__(self):
        return f'{self.code} {self.name}'
