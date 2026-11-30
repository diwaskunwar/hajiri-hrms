"""Customisable dashboards and scheduled reports (0049_insights)."""
from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models.functions import Now

from .base import CompanyQuerySet

__all__ = ['DashboardLayout', 'ReportSchedule']


class DashboardLayout(models.Model):
    """The cards a person chose for their dashboard in a company, in order."""
    pk = models.CompositePrimaryKey('user_id', 'company_id')
    user = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='+')
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='+')
    widgets = ArrayField(models.TextField(), db_default=[])
    updated_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'dashboard_layout'


class ReportSchedule(models.Model):
    """A saved or ready-made report sent automatically: every day, every week (on a weekday) or every month (on a day)."""
    class Frequency(models.TextChoices):
        DAILY = 'daily', 'Every day'
        WEEKLY = 'weekly', 'Every week'
        MONTHLY = 'monthly', 'Every month'

    id = models.UUIDField(primary_key=True, db_default=models.Func(function='uuidv7', output_field=models.UUIDField()))
    company = models.ForeignKey('hajiri.Company', models.DO_NOTHING, related_name='report_schedules')
    report = models.ForeignKey('hajiri.SavedReport', models.DO_NOTHING, related_name='schedules', blank=True, null=True)
    builtin = models.TextField(blank=True, null=True)               # a ready-made report ('attendance:daily'), or report
    frequency = models.TextField(choices=Frequency)
    weekday = models.SmallIntegerField(blank=True, null=True)       # 0 Sunday .. 6 Saturday
    day_of_month = models.SmallIntegerField(blank=True, null=True)  # 1..28, 0 = the last day
    recipients = ArrayField(models.UUIDField(), db_default=[])
    next_run_on = models.DateField()
    last_run_at = models.DateTimeField(blank=True, null=True)
    last_file = models.ForeignKey('hajiri.StoredFile', models.DO_NOTHING, related_name='+', blank=True, null=True)
    last_error = models.TextField(blank=True, null=True)
    active = models.BooleanField(db_default=True)
    created_by = models.ForeignKey('hajiri.AppUser', models.DO_NOTHING, related_name='+', db_column='created_by')
    created_at = models.DateTimeField(db_default=Now())

    company_scope = 'company'
    objects = CompanyQuerySet.as_manager()

    class Meta:
        db_table = 'report_schedule'
