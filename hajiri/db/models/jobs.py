"""Job architecture (hajiri/jobs): job families, grades with pay bands, the versioned job description library and its
acknowledgements, and merit (increment) cycles with their per-person proposals. Migration 0046_jobs."""
from django.db import models
from django.db.models.functions import Now

from .base import CompanyQuerySet

__all__ = ['JobFamily', 'JobGrade', 'JobDescription', 'JdAcknowledgement', 'MeritCycle', 'MeritProposal', 'Position',
           'HeadcountPlan']

UUID7 = models.Func(function='uuidv7', output_field=models.UUIDField())


class JobFamily(models.Model):
    id = models.UUIDField(primary_key=True, db_default=UUID7)
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='job_families')
    code = models.TextField()
    name_en = models.TextField()
    description = models.TextField(blank=True, null=True)
    active = models.BooleanField(db_default=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'job_family'
        unique_together = (('company', 'code'),)

    def __str__(self):
        return str(self.name_en)


class JobGrade(models.Model):
    """A grade with its monthly basic pay band (minimum, midpoint, maximum). A band may be left empty until set."""
    id = models.UUIDField(primary_key=True, db_default=UUID7)
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='job_grades')
    code = models.TextField()
    name_en = models.TextField()
    rank = models.SmallIntegerField(blank=True, null=True)
    pay_min = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    pay_mid = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    pay_max = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    note = models.TextField(blank=True, null=True)
    active = models.BooleanField(db_default=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'job_grade'
        unique_together = (('company', 'code'),)

    def __str__(self):
        return str(self.name_en)


class JobDescription(models.Model):
    """One version of a designation's job description. Drafts are edited; publishing one retires the version in force;
    a published version is never edited again (a new draft is made from it)."""
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        PUBLISHED = 'published', 'Published'
        RETIRED = 'retired', 'Retired'

    id = models.UUIDField(primary_key=True, db_default=UUID7)
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='job_descriptions')
    designation = models.ForeignKey('hajiri.Designation', models.DO_NOTHING, related_name='job_descriptions')
    version = models.IntegerField()
    title = models.TextField()
    summary = models.TextField(db_default='')
    responsibilities = models.JSONField(db_default=models.Value([], output_field=models.JSONField()))
    requirements = models.JSONField(db_default=models.Value([], output_field=models.JSONField()))
    kpis = models.JSONField(db_default=models.Value([], output_field=models.JSONField()))
    status = models.TextField(choices=Status, db_default='draft')
    requires_ack = models.BooleanField(db_default=True)
    published_at = models.DateTimeField(blank=True, null=True)
    published_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='+', db_column='published_by', blank=True, null=True)
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='+', db_column='created_by', blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    updated_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'job_description'
        unique_together = (('designation', 'version'),)

    def __str__(self):
        return f'{self.title} v{self.version}'


class JdAcknowledgement(models.Model):
    """An employee confirmed (with their password) that they read a published job description version. Append-only."""
    id = models.UUIDField(primary_key=True, db_default=UUID7)
    jd = models.ForeignKey(JobDescription, models.DO_NOTHING, related_name='acknowledgements')
    employee = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='jd_acknowledgements')
    typed_name = models.TextField()
    acknowledged_at = models.DateTimeField(db_default=Now())
    user = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='+', blank=True, null=True)

    company_scope = 'employee__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'jd_acknowledgement'
        unique_together = (('jd', 'employee'),)

    def __str__(self):
        return f'JdAcknowledgement {self.id}'


class MeritCycle(models.Model):
    """An increment round: proposals built from performance ratings and the merit matrix, approved by a second HR or
    payroll user, then applied as salary revisions from effective_from (an arrears run pays a backdated revision)."""
    class Status(models.TextChoices):
        DRAFT = 'draft', 'Draft'
        SUBMITTED = 'submitted', 'Submitted'
        APPROVED = 'approved', 'Approved'
        APPLIED = 'applied', 'Applied'
        CANCELLED = 'cancelled', 'Cancelled'

    id = models.UUIDField(primary_key=True, db_default=UUID7)
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='merit_cycles')
    name = models.TextField()
    perf_cycle = models.ForeignKey('hajiri.PerfCycle', models.DO_NOTHING, related_name='merit_cycles', blank=True, null=True)
    effective_from = models.DateField()
    budget_pct = models.DecimalField(max_digits=5, decimal_places=2, db_default=0)
    matrix = models.JSONField()
    status = models.TextField(choices=Status, db_default='draft')
    note = models.TextField(blank=True, null=True)
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='+', db_column='created_by', blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    submitted_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='+', db_column='submitted_by', blank=True, null=True)
    submitted_at = models.DateTimeField(blank=True, null=True)
    approved_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='+', db_column='approved_by', blank=True, null=True)
    approved_at = models.DateTimeField(blank=True, null=True)
    applied_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='+', db_column='applied_by', blank=True, null=True)
    applied_at = models.DateTimeField(blank=True, null=True)

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'merit_cycle'

    def __str__(self):
        return str(self.name)


class MeritProposal(models.Model):
    id = models.UUIDField(primary_key=True, db_default=UUID7)
    cycle = models.ForeignKey(MeritCycle, models.DO_NOTHING, related_name='proposals')
    employee = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='merit_proposals')
    # monthly: amounts are the monthly BASIC; daily or hourly: the wage rate.
    basis = models.TextField(db_default='monthly')
    rating = models.DecimalField(max_digits=4, decimal_places=2, blank=True, null=True)
    grade = models.ForeignKey(JobGrade, models.DO_NOTHING, related_name='merit_proposals', blank=True, null=True)
    current_amount = models.DecimalField(max_digits=14, decimal_places=2)
    compa_ratio = models.DecimalField(max_digits=6, decimal_places=3, blank=True, null=True)
    suggested_pct = models.DecimalField(max_digits=5, decimal_places=2, db_default=0)
    proposed_pct = models.DecimalField(max_digits=5, decimal_places=2, db_default=0)
    new_amount = models.DecimalField(max_digits=14, decimal_places=2)
    note = models.TextField(blank=True, null=True)
    applied_at = models.DateTimeField(blank=True, null=True)

    company_scope = 'cycle__company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'merit_proposal'
        unique_together = (('cycle', 'employee'),)

    def __str__(self):
        return f'MeritProposal {self.id}'


class Position(models.Model):
    """
    A seat in the organisation (migration 0056): it exists whether or not someone sits in it. Vacant = active with no
    holder (or a holder who has left). Frozen = kept but not to be filled now; closed = no longer needed. One person
    holds at most one position (the database checks it).
    """
    class Status(models.TextChoices):
        ACTIVE = 'active', 'Active'
        FROZEN = 'frozen', 'Frozen'
        CLOSED = 'closed', 'Closed'

    id = models.UUIDField(primary_key=True, db_default=UUID7)
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='positions')
    code = models.TextField()
    title = models.TextField()
    designation = models.ForeignKey('hajiri.Designation', models.DO_NOTHING, related_name='positions', blank=True, null=True)
    org_unit = models.ForeignKey('hajiri.OrgUnit', models.DO_NOTHING, related_name='positions', blank=True, null=True)
    branch = models.ForeignKey('hajiri.Branch', models.DO_NOTHING, related_name='positions', blank=True, null=True)
    cost_centre = models.ForeignKey('hajiri.CostCentre', models.DO_NOTHING, related_name='positions', blank=True, null=True)
    reports_to = models.ForeignKey('self', models.DO_NOTHING, related_name='direct_positions', blank=True, null=True)
    fte = models.DecimalField(max_digits=3, decimal_places=2, db_default=1)
    budget_monthly = models.DecimalField(max_digits=12, decimal_places=2, blank=True, null=True)
    status = models.TextField(choices=Status, db_default='active')
    holder = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='positions', blank=True, null=True)
    filled_since = models.DateField(blank=True, null=True)
    note = models.TextField(blank=True, null=True)
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='+', db_column='created_by', blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'position'
        unique_together = (('company', 'code'),)

    def __str__(self):
        return f'{self.code} {self.title}'


class HeadcountPlan(models.Model):
    """How many people (and what monthly cost) a department is planned to have in a Nepali fiscal year (0056)."""
    id = models.UUIDField(primary_key=True, db_default=UUID7)
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='headcount_plans')
    org_unit = models.ForeignKey('hajiri.OrgUnit', models.DO_NOTHING, related_name='headcount_plans')
    fiscal_year = models.SmallIntegerField()                       # BS year the fiscal year starts in (2083 = 2083/84)
    planned_headcount = models.IntegerField()
    planned_monthly_cost = models.DecimalField(max_digits=14, decimal_places=2, blank=True, null=True)
    note = models.TextField(blank=True, null=True)
    updated_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='+', db_column='updated_by', blank=True, null=True)
    updated_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'headcount_plan'
        unique_together = (('company', 'org_unit', 'fiscal_year'),)
