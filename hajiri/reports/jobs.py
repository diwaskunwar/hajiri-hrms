"""Daily: send the scheduled reports that are due (hajiri.reports.schedules)."""
from hajiri.worker.registry import daily_job

from .schedules import run_due


@daily_job('scheduledReports')
def scheduled_reports_job(now):
    return run_due(now)
