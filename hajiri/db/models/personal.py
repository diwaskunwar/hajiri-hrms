"""Per-person settings that override the company's (0050_personal): attendance rules, contracts, and the devices that
receive push notifications."""
from django.db import models
from django.db.models.functions import Now

from .base import CompanyQuerySet

__all__ = ['EmployeeAttendanceRule', 'EmployeeContract', 'PushSubscription', 'PushKey', 'UserPreference']

UUID7 = models.Func(function='uuidv7', output_field=models.UUIDField())


class EmployeeAttendanceRule(models.Model):
    """One person's own attendance rules. Every value left empty uses their shift's (the company's) value."""
    employee = models.OneToOneField('hajiri.Employee', models.DO_NOTHING, primary_key=True, related_name='attendance_rule')
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='+')
    grace_in_min = models.SmallIntegerField(blank=True, null=True)
    grace_out_min = models.SmallIntegerField(blank=True, null=True)
    early_in_window_min = models.SmallIntegerField(blank=True, null=True)
    late_out_window_min = models.SmallIntegerField(blank=True, null=True)
    half_day_threshold_min = models.SmallIntegerField(blank=True, null=True)
    absent_threshold_min = models.SmallIntegerField(blank=True, null=True)
    break_minutes = models.SmallIntegerField(blank=True, null=True)
    note = models.TextField(blank=True, null=True)
    updated_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='+', db_column='updated_by', blank=True, null=True)
    updated_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'employee_attendance_rule'


class EmployeeContract(models.Model):
    """A person's employment terms over time: probation, permanent, a fixed-term contract and its renewals."""
    class Kind(models.TextChoices):
        PROBATION = 'probation', 'Probation'
        PERMANENT = 'permanent', 'Permanent'
        FIXED_TERM = 'fixed_term', 'Fixed-term contract'
        PART_TIME = 'part_time', 'Part-time'
        CASUAL = 'casual', 'Casual / daily wage'
        INTERN = 'intern', 'Intern / trainee'
        CONSULTANT = 'consultant', 'Consultant'

    id = models.UUIDField(primary_key=True, db_default=UUID7)
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='employee_contracts')
    employee = models.ForeignKey('hajiri.Employee', models.DO_NOTHING, related_name='contracts')
    kind = models.TextField(choices=Kind)
    start_date = models.DateField()
    end_date = models.DateField(blank=True, null=True)
    note = models.TextField(blank=True, null=True)
    file = models.ForeignKey('hajiri.StoredFile', models.DO_NOTHING, related_name='+', blank=True, null=True)
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='+', db_column='created_by', blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'employee_contract'


class PushSubscription(models.Model):
    """A browser or phone that asked to receive this person's notifications (Web Push)."""
    id = models.UUIDField(primary_key=True, db_default=UUID7)
    user = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='push_subscriptions')
    endpoint = models.TextField(unique=True)
    p256dh = models.TextField()
    auth = models.TextField()
    user_agent = models.TextField(blank=True, null=True)
    created_at = models.DateTimeField(db_default=Now())
    last_used_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        db_table = 'push_subscription'


class PushKey(models.Model):
    """The server's Web Push (VAPID) key pair, made once; the private key is encrypted."""
    id = models.SmallIntegerField(primary_key=True)
    public_key = models.TextField()
    private_key_enc = models.BinaryField()
    created_at = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = 'push_key'


class UserPreference(models.Model):
    """One person's own settings that follow them to any device: 'appearance' (theme, light or dark, density, text
    size, motion, glass) and 'nav' (hidden menu entries, pinned shortcuts, section order)."""
    id = models.UUIDField(primary_key=True, db_default=UUID7)
    user = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='preferences')
    key = models.TextField()
    value = models.JSONField()
    updated_at = models.DateTimeField(db_default=Now())

    class Meta:
        db_table = 'user_preference'
        constraints = [models.UniqueConstraint(fields=['user', 'key'], name='user_preference_user_key_uniq')]
