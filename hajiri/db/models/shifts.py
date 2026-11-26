"""Shifts tables. Generated from the SQL schema, then edited by hand.

Foreign keys use DO_NOTHING: the database enforces ON DELETE (cascade, set null or restrict) itself.
"""
from django.contrib.postgres.fields import ArrayField, DateRangeField
from django.db import models
from django.db.models.functions import Now

from .base import CompanyQuerySet


class BsCalendar(models.Model):
    pk = models.CompositePrimaryKey('bs_year', 'bs_month', 'bs_day')
    bs_year = models.SmallIntegerField()
    bs_month = models.SmallIntegerField()
    bs_day = models.SmallIntegerField()
    bs_date = models.TextField()
    ad_date = models.DateField(unique=True)

    class Meta:
        db_table = 'bs_calendar'

    def __str__(self):
        return f'BsCalendar {self.pk}'


class BsCalendarMonth(models.Model):
    """
    The length of one BS month and where it comes from (hajiri/core/bs_months.py).
    Append-only: a correction adds rows and the newest row of a month (highest id) is the one in force, so earlier
    values stay on record. Install-wide data, like the bs_calendar day table it describes.

    status: official (checked against a Government of Nepal source, `source_ref` names it), secondary (historical
    lengths from published tables, not checked against an official source) or projected (no official source yet:
    payroll periods, runs and holiday imports in such a month need an explicit, audited override).
    """
    class Status(models.TextChoices):
        OFFICIAL = 'official', 'Official'
        SECONDARY = 'secondary', 'Secondary source'
        PROJECTED = 'projected', 'Projected'

    id = models.BigAutoField(primary_key=True)
    bs_year = models.SmallIntegerField()
    bs_month = models.SmallIntegerField()
    days = models.SmallIntegerField()
    start_ad = models.DateField()
    status = models.TextField(choices=Status)
    source_ref = models.TextField(blank=True, null=True)
    source_url = models.TextField(blank=True, null=True)
    note = models.TextField(blank=True, null=True)
    verified_at = models.DateTimeField(blank=True, null=True)
    verified_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='bs_calendar_months_as_verified_by',
                                    db_column='verified_by', blank=True, null=True)
    correction = models.ForeignKey('hajiri.BsCalendarCorrection', models.DO_NOTHING, related_name='month_rows', blank=True,
                                   null=True)
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = 'bs_calendar_month'

    def __str__(self):
        return f'BsCalendarMonth {self.bs_year}-{self.bs_month:02d} ({self.status})'


class BsCalendarCorrection(models.Model):
    """
    A proposed change to BS month lengths or their status and source (hajiri/core/bs_corrections.py): its diff and
    impact report are worked out before anyone approves it, a second platform administrator approves it through the
    approval workflow (signed decision), and only then is it applied. `company` is the company whose approval inbox
    carries it; the calendar itself is install-wide.
    """
    class Status(models.TextChoices):
        PENDING = 'pending', 'Waiting for approval'
        APPLIED = 'applied', 'Approved and applied'
        REJECTED = 'rejected', 'Rejected'
        CANCELLED = 'cancelled', 'Cancelled'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='bs_calendar_corrections')
    status = models.TextField(choices=Status, db_default='pending')
    months = models.JSONField()
    reason = models.TextField()
    report = models.JSONField()
    result = models.JSONField(blank=True, null=True)
    requested_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='bs_calendar_corrections',
                                     db_column='requested_by')
    workflow_instance = models.ForeignKey('hajiri.WorkflowInstance', models.DO_NOTHING, related_name='bs_calendar_corrections',
                                          blank=True, null=True)
    decided_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='bs_calendar_corrections_as_decided_by',
                                   db_column='decided_by', blank=True, null=True)
    decided_at = models.DateTimeField(blank=True, null=True)
    decision_reason = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'bs_calendar_correction'

    def __str__(self):
        return f'BsCalendarCorrection {self.id} ({self.status})'


class HolidayCalendar(models.Model):
    """
    A company's public holidays for one BS year, built (draft), reviewed and published.
    Holidays of a draft calendar apply to nobody until it is published; a holiday without a calendar (rows made before
    calendars existed, or by code that predates them) applies as if published.
    """
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        PUBLISHED = 'published', 'Published'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='holiday_calendars')
    bs_year = models.SmallIntegerField()
    status = models.TextField(choices=Status, db_default='draft')
    published_at = models.DateTimeField(blank=True, null=True)
    published_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='holiday_calendars_as_published_by',
                                     db_column='published_by', blank=True, null=True)
    note = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='holiday_calendars_as_created_by',
                                   db_column='created_by', blank=True, null=True)

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'holiday_calendar'
        unique_together = (('company', 'bs_year'),)

    def __str__(self):
        return f'HolidayCalendar {self.bs_year}'


class Holiday(models.Model):
    """
    One public holiday of a company. Besides the date and who it is for, it records where it comes from (`source`,
    `source_ref`, `source_url`, `source_date`), whether its date is fixed or an expected date that waits for a notice
    (`date_rule` tentative, never confirmed), and whether it is confirmed, provisional or cancelled (`status`;
    cancelling keeps the row). Who it applies to beyond the branch and `gender_scope` is data: HolidayApplicability
    rows. There is no `paid` flag: payroll pays a Holiday like a working day on a monthly salary and on a daily wage
    that pays the paid days; a daily wage on worked days and an hourly wage pay the hours or days worked.
   
    """
    class GenderScope(models.TextChoices):
        ALL = 'all', 'All'
        FEMALE = 'female', 'Female'

    class Kind(models.TextChoices):
        NATIONAL_FESTIVAL = 'national_festival', 'National festival'
        NATIONAL_DAY = 'national_day', 'National day'
        COMMUNITY = 'community', 'Community festival'
        WOMEN = 'women', 'Women'
        EDUCATION = 'education', 'Educational institutions'
        REGIONAL = 'regional', 'Regional (district or valley)'
        DISABILITY = 'disability', 'Persons with disabilities'
        RELIGION = 'religion', 'One faith'
        EXTRA_NOTICE = 'extra_notice', 'Added by a later notice'
        PROVINCE = 'province', 'Province holiday'
        COMPANY = 'company', 'Company holiday'

    class Source(models.TextChoices):
        RAJPATRA = 'rajpatra', 'Nepal Rajpatra'
        MOHA_NOTICE = 'moha_notice', 'MoHA notice'
        CABINET = 'cabinet', 'Cabinet decision'
        PROVINCE = 'province', 'Province government'
        LOCAL_LEVEL = 'local_level', 'Local level'
        COMPANY = 'company', 'The company'
        GROUP_POLICY = 'group_policy', 'Group policy'
        EXISTING = 'existing', 'Entered before sources were recorded'

    class DateRule(models.TextChoices):
        FIXED = 'fixed', 'Fixed date'
        TENTATIVE = 'tentative', 'Expected date, awaiting a notice'

    class Status(models.TextChoices):
        PROVISIONAL = 'provisional', 'Provisional'
        CONFIRMED = 'confirmed', 'Confirmed'
        CANCELLED = 'cancelled', 'Cancelled'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='holidays')
    branch = models.ForeignKey('hajiri.Branch', models.DO_NOTHING, related_name='holidays', blank=True, null=True)
    local_date = models.DateField()
    bs_date = models.TextField(blank=True, null=True)
    name_en = models.TextField()
    name_ne = models.TextField(blank=True, null=True)
    gender_scope = models.TextField(choices=GenderScope, db_default='all')
    optional = models.BooleanField(db_default=False)
    calendar = models.ForeignKey(HolidayCalendar, models.DO_NOTHING, related_name='holidays', blank=True, null=True)
    kind = models.TextField(choices=Kind, db_default='company')
    source = models.TextField(choices=Source, db_default='company')
    source_ref = models.TextField(blank=True, null=True)
    source_url = models.TextField(blank=True, null=True)
    source_date = models.DateField(blank=True, null=True)
    date_rule = models.TextField(choices=DateRule, db_default='fixed')
    status = models.TextField(choices=Status, db_default='confirmed')
    counts_toward_sec41 = models.BooleanField(db_default=True)
    observances = ArrayField(models.TextField(), db_default=[])
    catalog_key = models.TextField(blank=True, null=True)
    note = models.TextField(blank=True, null=True)
    cancel_reason = models.TextField(blank=True, null=True)
    cancelled_at = models.DateTimeField(blank=True, null=True)
    cancelled_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='holidays_as_cancelled_by',
                                     db_column='cancelled_by', blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='holidays_as_created_by',
                                   db_column='created_by', blank=True, null=True)
    updated_at = models.DateTimeField(blank=True, null=True)
    updated_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='holidays_as_updated_by',
                                   db_column='updated_by', blank=True, null=True)

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'holiday'
        unique_together = (('company', 'branch', 'local_date', 'name_en'),)

    def __str__(self):
        return str(self.name_en)


class HolidayAdjustment(models.Model):
    """
    A holiday change that would change a day payroll has already locked, or the day type of overtime already approved
    or paid (shifts/holiday_adjustments.py). The locked day, the approved slip and the
    payslip are never rewritten: HR and payroll settle the difference through a later run (an ARREARS one-time input)
    or dismiss it with a reason. One open item per employee, day and kind; a later change
    updates it, and one that puts the day back closes it.
    """
    class Kind(models.TextChoices):
        LOCKED_DAY = 'locked_day', 'Attendance day locked by payroll'
        OT_SLIP = 'ot_slip', 'Overtime already approved or paid'

    class Status(models.TextChoices):
        OPEN = 'open', 'Open'
        ARREARS = 'arrears', 'Settled through a payroll run'
        DISMISSED = 'dismissed', 'Dismissed'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='holiday_adjustments')
    employee = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='holiday_adjustments')
    local_date = models.DateField()
    kind = models.TextField(choices=Kind)
    reason = models.TextField()
    status = models.TextField(choices=Status, db_default='open')
    attendance_day = models.ForeignKey('hajiri.AttendanceDay', models.DO_NOTHING, related_name='holiday_adjustments',
                                       blank=True, null=True)
    ot_slip = models.ForeignKey('hajiri.OtSlip', models.DO_NOTHING, related_name='holiday_adjustments', blank=True, null=True)
    paid_by_run = models.ForeignKey('hajiri.PayrollRun', models.DO_NOTHING, related_name='holiday_adjustments',
                                    blank=True, null=True)
    before = models.JSONField()
    after = models.JSONField()
    effect = models.TextField()
    resolution = models.JSONField(blank=True, null=True)
    resolved_at = models.DateTimeField(blank=True, null=True)
    resolved_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='holiday_adjustments_as_resolved_by',
                                    db_column='resolved_by', blank=True, null=True)
    notified_at = models.DateTimeField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'holiday_adjustment'

    def __str__(self):
        return f'HolidayAdjustment {self.local_date} {self.kind}'


class HolidayApplicability(models.Model):
    """
    Who a holiday applies to, as data: every dimension present must match (any of its
    values), on top of the branch, `gender_scope` and, for an optional holiday, the employee's election. Dimensions
    are listed in shifts/holiday_rules.py (gender, disability, province, district, municipality, employment_type, and
    any another module registers). Religion is never one of them.
    """
    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    holiday = models.ForeignKey(Holiday, models.DO_NOTHING, related_name='applicability')
    dimension = models.TextField()
    value = models.TextField()

    company_scope = 'holiday__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'holiday_applicability'
        unique_together = (('holiday', 'dimension', 'value'),)

    def __str__(self):
        return f'{self.dimension}={self.value}'


class HolidayElection(models.Model):
    """
    An employee's choice to take an optional holiday: a day the notice gives only to those who observe it (Jitiya,
    Mohammad Jayanti, Guru Nanak Jayanti, ...). An optional holiday is a holiday for exactly the employees with an
    active election, never for everyone and never for no one. The election names one
    holiday, or an observance code that covers every holiday carrying it, so it carries over to later years. Religion is
    never recorded: the employee elects a day, not a faith. Withdrawn elections are kept (withdrawn_at).
    """
    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='holiday_elections')
    employee = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='holiday_elections')
    holiday = models.ForeignKey(Holiday, models.DO_NOTHING, related_name='holiday_elections', blank=True, null=True)
    observance = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='holiday_elections_as_created_by',
                                   db_column='created_by', blank=True, null=True)
    withdrawn_at = models.DateTimeField(blank=True, null=True)
    withdrawn_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='holiday_elections_as_withdrawn_by',
                                     db_column='withdrawn_by', blank=True, null=True)

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'holiday_election'

    def __str__(self):
        return f'HolidayElection {self.id}'


class Roster(models.Model):
    class Source(models.TextChoices):
        MANUAL = 'manual', 'Set by hand'
        PATTERN = 'pattern', 'From a rotation pattern'

    pk = models.CompositePrimaryKey('employee_id', 'local_date')
    employee = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='rosters')
    local_date = models.DateField()
    shift = models.ForeignKey('Shift', models.DO_NOTHING, related_name='rosters', blank=True, null=True)
    # A cell written by applying a rotation is 'pattern'; re-applying keeps cells set by hand (workforce/rotation.py).
    source = models.TextField(choices=Source, db_default='manual')

    company_scope = 'employee__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'roster'

    def __str__(self):
        return f'Roster {self.pk}'


class RuleVersion(models.Model):
    """A dated statutory value (tax slabs, SSF/PF rates, minimum wage, ...). Install-wide, not company data: every
    company's payroll reads the same versions, and only approved versions are used (payroll/rules.py). Only a
    platform administrator (or the statutory_rules command) adds or approves one, and never the same person both."""

    class ApprovalSource(models.TextChoices):
        USER = 'user', 'Approved in the app by a platform administrator'
        CLI = 'cli', 'Approved with manage.py statutory_rules'
        SEED = 'seed', 'Shipped with the release'
        MIGRATION = 'migration', 'In force when approval became mandatory'
        LEGACY = 'legacy', 'Approved by company HR before platform approval existed'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    rule_key = models.TextField()
    jurisdiction = models.TextField(db_default='NP')
    valid_from_ad = models.DateField()
    valid_to_ad = models.DateField(blank=True, null=True)
    valid_from_bs = models.TextField()
    valid_to_bs = models.TextField(blank=True, null=True)
    value = models.JSONField()
    source_url = models.TextField(blank=True, null=True)
    note = models.TextField(blank=True, null=True)
    approved_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='rule_versions_as_approved_by', db_column='approved_by', blank=True, null=True)
    approved_at = models.DateTimeField(blank=True, null=True)
    supersedes = models.ForeignKey('self', models.DO_NOTHING, related_name='rule_versions_as_supersedes', blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='rule_versions_as_created_by', db_column='created_by',
                                   blank=True, null=True)
    approval_source = models.TextField(choices=ApprovalSource, blank=True, null=True)
    approval_note = models.TextField(blank=True, null=True)

    # Install-wide, so a plain manager with no for_company(): the old company_scope ('approved_by__company') was wrong,
    # and filtering by it would have shown a company only the versions its own HR happened to approve.
    objects = models.Manager()

    class Meta:
        db_table = 'rule_version'

    def __str__(self):
        return f'RuleVersion {self.id}'


class Shift(models.Model):
    class PairingMode(models.TextChoices):
        ALTERNATING = 'alternating', 'Alternating'
        STRICT_LOG_TYPE = 'strict_log_type', 'Strict log type'
        FIRST_LAST = 'first_last', 'First last'

    class RoundingDirection(models.TextChoices):
        NEAREST = 'nearest', 'Nearest'
        DOWN = 'down', 'Down'
        UP = 'up', 'Up'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='shifts')
    code = models.TextField()
    name_en = models.TextField()
    name_ne = models.TextField(blank=True, null=True)
    start_time = models.TimeField()
    end_time = models.TimeField()
    grace_in_min = models.SmallIntegerField(db_default=0)
    grace_out_min = models.SmallIntegerField(db_default=0)
    early_in_window_min = models.SmallIntegerField(db_default=60)
    late_out_window_min = models.SmallIntegerField(db_default=360)
    break_minutes = models.SmallIntegerField(db_default=0)
    half_day_threshold_min = models.SmallIntegerField(db_default=240)
    absent_threshold_min = models.SmallIntegerField(db_default=120)
    pairing_mode = models.TextField(choices=PairingMode, db_default='alternating')
    rounding_min = models.SmallIntegerField(db_default=0)
    rounding_direction = models.TextField(choices=RoundingDirection, db_default='nearest')

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'shift'
        unique_together = (('company', 'code'),)

    def __str__(self):
        return str(self.name_en)


class ShiftAssignment(models.Model):
    pk = models.CompositePrimaryKey('employee_id', 'valid')
    employee = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='shift_assignments')
    shift = models.ForeignKey(Shift, models.DO_NOTHING, related_name='shift_assignments')
    valid = DateRangeField()

    company_scope = 'employee__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'shift_assignment'

    def __str__(self):
        return f'ShiftAssignment {self.pk}'


class ShiftSwap(models.Model):
    class Status(models.TextChoices):
        AWAITING_COLLEAGUE = 'awaiting_colleague', 'Awaiting colleague'
        PENDING = 'pending', 'Pending'
        APPROVED = 'approved', 'Approved'
        REJECTED = 'rejected', 'Rejected'
        DECLINED = 'declined', 'Declined'
        CANCELLED = 'cancelled', 'Cancelled'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='shift_swaps')
    requester = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='shift_swaps_as_requester')
    colleague = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='shift_swaps_as_colleague')
    local_date = models.DateField()
    requester_shift = models.ForeignKey(Shift, models.DO_NOTHING, related_name='shift_swaps_as_requester_shift', blank=True, null=True)
    colleague_shift = models.ForeignKey(Shift, models.DO_NOTHING, related_name='shift_swaps_as_colleague_shift', blank=True, null=True)
    reason = models.TextField(blank=True, null=True)
    status = models.TextField(choices=Status, db_default='awaiting_colleague')
    colleague_note = models.TextField(blank=True, null=True)
    workflow_instance_id = models.UUIDField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    decided_at = models.DateTimeField(blank=True, null=True)

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'shift_swap'
        unique_together = (('requester', 'local_date'),)

    def __str__(self):
        return f'ShiftSwap {self.id}'
