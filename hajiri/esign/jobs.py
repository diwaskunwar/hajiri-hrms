"""Daily e-signature job: reminders for documents due within two days or overdue."""
from hajiri.worker.registry import daily_job

from .services import overdue_reminders


@daily_job('esign')
def esign_daily(now):
    return {'reminded': overdue_reminders(now.date())}
