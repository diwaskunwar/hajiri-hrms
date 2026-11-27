"""Job architecture (hajiri/jobs): job families, grades with pay bands, the versioned job description library and its
acknowledgements, and merit (increment) cycles with their per-person proposals. Migration 0046_jobs."""
from django.db import models
from django.db.models.functions import Now

from .base import CompanyQuerySet

__all__ = ['JobFamily', 'JobGrade', 'JobDescription', 'JdAcknowledgement', 'MeritCycle', 'MeritProposal']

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
