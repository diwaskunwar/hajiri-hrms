"""
The retention schedule, run every night by the worker
(jobs.py).

Per company, every category starts as a dry run. Each night the job writes a report of what each category would delete
(retention_review, the current unsigned row). HR reads it and signs it off for the categories it accepts. That sign-off
is the explicit enable step. From the next run on, the job deletes in those categories, and each deletion gets an audit
entry. A company where nobody signed off loses nothing. A failed run rolls back, is logged, and HR and administrators
get an e-mail.

The horizons and where they come from. None is a statute we read, so all three need counsel's confirmation:

- biometric templates: 30 days after the employee's exit. Source: the employee notice (devices/biometrics.py
  RETENTION).
- attendance: 5 years after the day. Source: a vendor guide says at least 2 years and
  recommends 5 (LeaveBalance). The retention rule of the Labour Rules 2075 was not retrieved.
- payroll: 7 years after the end of the payroll period. Source: "Payroll records: keep at least 7 years
  (practice)" (Frontline), and the tax-audit horizon in practice.

What stays on purpose, and is shown under "kept" in the report: punches and quarantined punches (punch_event and
punch_quarantine are append-only, a trigger refuses DELETE for every role; removing a month of punches means detaching
its partition as the schema owner, an operator decision), salary history (append-only), payroll runs and periods
(company totals and the maker-checker record), payslips of locked runs (the payroll lock, payslip_locked_guard, refuses
DELETE: deleting them after 7 years needs an owner-reviewed exception in that guard), payslips that a loan installment
still points to, and anything in the audit log (immutable).
"""
from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta

from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Now

from hajiri.core import settings_store
from hajiri.core.audit import audit
from hajiri.core.clock import npt_today
from hajiri.db.models import (AttendanceDay, BankFile, BiometricTemplate, Employee, FieldVisit, HolidayAdjustment,
                              HolidayElection, LoanInstallment, OtSlip, PayrollHold, PayrollInput, PayrollRun, Payslip,
                              PayslipLine, PunchEvent, PunchPhoto, PunchQuarantine, RegularisationRequest,
                              RetentionReview, SalaryAssignmentHistory, StoredFile, WorkBreak)

log = logging.getLogger('hajiri.privacy')

#: company_setting key holding the categories HR enabled ({"enabled": [...], "reviewId", "at", "by"}). Not one of the
#: settings the Settings page lists or saves: it changes only through a sign-off or a disable (audited).
STATE_KEY = 'privacy.retention'
#: HR signs off a report at most this old, so what was reviewed is close to what the first run deletes.
SIGN_OFF_MAX_AGE = timedelta(days=7)


def _years_before(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year - years)
    except ValueError:                      # 29 February
        return d.replace(year=d.year - years, day=28)


# ---------------------------------------------------------------- biometric templates
def _exited(company_id: str, cutoff: date):
    return Employee.objects.for_company(company_id).filter(exit_date__isnull=False, exit_date__lt=cutoff)


def _templates(company_id: str, cutoff: date):
    return BiometricTemplate.objects.for_company(company_id).filter(
        shredded_at__isnull=True, employee__in=_exited(company_id, cutoff))


def templates_count(company_id: str, cutoff: date) -> dict:
    return {'delete': {'biometric_template': _templates(company_id, cutoff).count()}, 'keep': {}}


def templates_apply(company_id: str, cutoff: date) -> dict:
    """Crypto-shredding as devices.biometrics does it: the ciphertext emptied, the row kept as a record it existed."""
    return {'biometric_template': _templates(company_id, cutoff).update(ciphertext=b'', shredded_at=Now())}


# ---------------------------------------------------------------- attendance
def _elections(company_id: str, cutoff: date):
    """Optional-holiday elections that no longer bear on a day the schedule keeps: for a holiday before the cutoff,
    withdrawn before it, or of someone who left before it. Observing a festival can reveal a religious belief, so an
    election goes with the attendance it explained."""
    return HolidayElection.objects.for_company(company_id).filter(
        Q(holiday__local_date__lt=cutoff) | Q(withdrawn_at__date__lt=cutoff) | Q(employee__exit_date__lt=cutoff))


def _attendance(company_id: str, cutoff: date) -> dict:
    return {
        'attendance_day': AttendanceDay.objects.for_company(company_id).filter(local_date__lt=cutoff),
        'work_break': WorkBreak.objects.for_company(company_id).filter(local_date__lt=cutoff),
        'regularisation_request': RegularisationRequest.objects.for_company(company_id).filter(local_date__lt=cutoff)
        .exclude(status=RegularisationRequest.Status.PENDING),
        'punch_photo': PunchPhoto.objects.for_company(company_id).filter(local_date__lt=cutoff),
        'field_visit': FieldVisit.objects.for_company(company_id).filter(local_date__lt=cutoff),
        'holiday_election': _elections(company_id, cutoff),
    }


def attendance_count(company_id: str, cutoff: date) -> dict:
    keep = {'punch_event (append-only)': PunchEvent.objects.for_company(company_id).filter(local_date__lt=cutoff),
            'punch_quarantine (append-only)': PunchQuarantine.objects.for_company(company_id).filter(local_date__lt=cutoff)}
    return {'delete': {k: qs.count() for k, qs in _attendance(company_id, cutoff).items()},
            'keep': {k: qs.count() for k, qs in keep.items()}}


def attendance_apply(company_id: str, cutoff: date) -> dict:
    sets = _attendance(company_id, cutoff)
    # OT slips and holiday adjustments belong to payroll: they lose the link to the day, not their record.
    OtSlip.objects.for_company(company_id).filter(attendance_day__in=sets['attendance_day']).update(attendance_day=None)
    HolidayAdjustment.objects.for_company(company_id).filter(attendance_day__in=sets['attendance_day']).update(
        attendance_day=None)
    photos = list(sets['field_visit'].filter(photo_file__isnull=False).values_list('photo_file_id', flat=True))
    out = {k: qs.delete()[0] for k, qs in sets.items()}
    # A field visit's photo is a stored file: wiped like files.store.delete_file (the row stays as a record).
    out['stored_file (visit photos wiped)'] = StoredFile.objects.for_company(company_id).filter(
        pk__in=photos, deleted_at__isnull=True).update(data_enc=None, deleted_at=Now())
    return out


# ---------------------------------------------------------------- payroll
def _payroll(company_id: str, cutoff: date) -> tuple[dict, dict]:
    runs = PayrollRun.objects.for_company(company_id).filter(period__end_ad__lt=cutoff)
    payslips = Payslip.objects.for_company(company_id).filter(run__in=runs)
    on_loans = LoanInstallment.objects.for_company(company_id).filter(payslip__in=payslips).values('payslip_id')
    # A locked run's payslips cannot be deleted (payslip_locked_guard refuses it for every role): kept and counted.
    unlocked = payslips.filter(run__locked_at__isnull=True)
    free = unlocked.exclude(pk__in=on_loans)
    held = PayrollHold.Status.HELD, PayrollHold.Status.RELEASING
    delete = {
        'payslip_line': PayslipLine.objects.for_company(company_id).filter(payslip__in=free),
        'payslip': free,
        'payroll_input': PayrollInput.objects.for_company(company_id).filter(run__in=runs),
        'payroll_hold': PayrollHold.objects.for_company(company_id).filter(run__in=runs).exclude(status__in=held),
        'bank_file': BankFile.objects.for_company(company_id).filter(run__in=runs),
        'ot_slip': OtSlip.objects.for_company(company_id).filter(local_date__lt=cutoff),
    }
    keep = {
        'payroll_run (company totals)': runs,
        'payslip (run locked: the payroll lock refuses deletion)': payslips.filter(run__locked_at__isnull=False),
        'payslip (a loan installment points to it)': unlocked.filter(pk__in=on_loans),
        'salary_assignment_history (append-only)': SalaryAssignmentHistory.objects.for_company(company_id)
        .filter(changed_at__date__lt=cutoff),
        # The calendar keeps these for good (no DELETE for the runtime role).
        'holiday_adjustment (kept for good by the calendar)': HolidayAdjustment.objects.for_company(company_id)
        .filter(local_date__lt=cutoff),
    }
    return delete, keep


def payroll_count(company_id: str, cutoff: date) -> dict:
    delete, keep = _payroll(company_id, cutoff)
    return {'delete': {k: qs.count() for k, qs in delete.items()}, 'keep': {k: qs.count() for k, qs in keep.items()}}


def payroll_apply(company_id: str, cutoff: date) -> dict:
    delete, _ = _payroll(company_id, cutoff)
    # The day records and holiday adjustments point at OT slips too; those links go first (the day follows the
    # attendance horizon, the adjustment is kept).
    AttendanceDay.objects.for_company(company_id).filter(ot_slip__in=delete['ot_slip']).update(ot_slip=None)
    HolidayAdjustment.objects.for_company(company_id).filter(ot_slip__in=delete['ot_slip']).update(ot_slip=None)
    out = {}
    for table in ('payslip_line', 'payslip', 'payroll_input', 'payroll_hold', 'bank_file', 'ot_slip'):
        out[table] = delete[table].delete()[0]
    return out


# ---------------------------------------------------------------- the schedule
@dataclass(frozen=True)
class Category:
    key: str
    label: str
    horizon: str
    source: str
    cutoff: Callable[[date], date]
    count: Callable[[str, date], dict]
    apply: Callable[[str, date], dict]
    #: False: the horizon is a recommendation to confirm with counsel, not a verified rule.
    confirmed: bool = False


CATEGORIES: tuple[Category, ...] = (
    Category('biometric_templates', 'Biometric templates of people who left', '30 days after the exit date',
             'Employee notice (devices/biometrics.py RETENTION)',
             lambda today: today - timedelta(days=30), templates_count, templates_apply),
    Category('attendance', 'Daily attendance records', '5 years after the day',
             'Attendance register (vendor guide: at least 2 years, recommends 5). '
             'Labour Rules 2075 retention rule not retrieved',
             lambda today: _years_before(today, 5), attendance_count, attendance_apply),
    Category('payroll', 'Payslips and payroll inputs', '7 years after the end of the payroll period',
             'Payroll records: keep at least 7 years (practice), the tax-audit horizon',
             lambda today: _years_before(today, 7), payroll_count, payroll_apply),
)
BY_KEY = {c.key: c for c in CATEGORIES}


def schedule() -> list[dict]:
    return [{'key': c.key, 'label': c.label, 'horizon': c.horizon, 'source': c.source, 'confirmed': c.confirmed,
             'needsConfirmation': 'Confirm with counsel' if not c.confirmed else None}
            for c in CATEGORIES]


def enabled_categories(company_id: str) -> list[str]:
    """The categories HR enabled, in schedule order."""
    state = settings_store.get_setting(company_id, STATE_KEY) or {}
    return [c.key for c in CATEGORIES if c.key in set(state.get('enabled', []))]


def build_report(company_id: str, today: date) -> dict:
    """What every category would delete today, and what it keeps (counts only; never a name or a value)."""
    enabled = set(enabled_categories(company_id))
    cats = []
    for c in CATEGORIES:
        cutoff = c.cutoff(today)
        counts = c.count(company_id, cutoff)
        cats.append({'key': c.key, 'label': c.label, 'horizon': c.horizon, 'source': c.source,
                     'confirmed': c.confirmed, 'cutoff': cutoff.isoformat(), 'enabled': c.key in enabled,
                     'wouldDelete': counts['delete'], 'kept': counts['keep']})
    return {'companyId': str(company_id), 'asOf': today.isoformat(), 'categories': cats}


def report_sha256(report: dict) -> str:
    return hashlib.sha256(json.dumps(report, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def pending(report: dict) -> list[str]:
    """Categories that are not enabled and would delete something."""
    return [c['key'] for c in report['categories'] if not c['enabled'] and any(c['wouldDelete'].values())]


def current_review(company_id: str):
    return (RetentionReview.objects.for_company(company_id).filter(signed_off_at__isnull=True)
            .order_by('-generated_at').first())


def save_report(company_id: str, report: dict) -> RetentionReview:
    """The current (unsigned) review, refreshed with today's report."""
    row = current_review(company_id)
    digest = report_sha256(report)
    if row is None:
        return RetentionReview.objects.create(company_id=company_id, report=report, report_sha256=digest)
    RetentionReview.objects.for_company(company_id).filter(pk=row.pk).update(report=report, report_sha256=digest,
                                                                            generated_at=Now())
    row.refresh_from_db()
    return row


def _notify_hr(company_id: str, review: RetentionReview) -> None:
    from hajiri.notifications.service import notify_role
    if review.notified_at is not None or not pending(review.report):
        return
    cats = ', '.join(BY_KEY[k].label.lower() for k in pending(review.report))
    notify_role(str(company_id), 'hr', template='privacy.retention_review',
                title='Retention report to review',
                body=(f'The retention schedule would delete records in: {cats}. Nothing is deleted until HR reviews the '
                      'report and signs it off (Settings, Privacy and retention).'),
                payload={'reviewId': str(review.id)}, channels=('email',))
    RetentionReview.objects.for_company(company_id).filter(pk=review.pk).update(notified_at=Now())


def run_company(company_id: str, today: date) -> dict:
    """One company's run: delete in the enabled categories (one audit entry each), then refresh the dry-run report."""
    applied = {}
    for key in enabled_categories(company_id):
        c = BY_KEY[key]
        cutoff = c.cutoff(today)
        deleted = c.apply(company_id, cutoff)
        if any(deleted.values()):
            audit('retention.apply', 'retention_review', row_id=key,
                  after={'companyId': str(company_id), 'category': key, 'cutoff': cutoff.isoformat(), 'deleted': deleted})
        applied[key] = deleted
    review = save_report(company_id, build_report(company_id, today))
    _notify_hr(company_id, review)
    return {'applied': applied, 'pending': pending(review.report), 'reviewId': str(review.id)}


def _alert(company_id: str, error: Exception) -> None:
    """A failed run: HR and administrators of the company hear about it by e-mail (the error type only)."""
    from hajiri.notifications.service import notify, user_ids_with_role
    title = 'The retention schedule failed'
    body = (f'Tonight\'s retention run failed ({type(error).__name__}) and changed nothing. The worker log has the '
            'details; the run is tried again tomorrow night.')
    for uid in dict.fromkeys(user_ids_with_role(str(company_id), 'hr') + user_ids_with_role(str(company_id), 'admin')):
        notify(company_id=str(company_id), user_id=uid, template='privacy.retention_failed', title=title, body=body,
               payload={'error': type(error).__name__}, channels=('email',))


def run_all(now=None, today: date | None = None) -> dict:
    """The nightly job over every company. Each company runs in its own savepoint: one failure rolls back that
    company's run only, is logged, and raises the alert."""
    from hajiri.db.models import Company
    today = today or npt_today()
    out = {'companies': 0, 'failed': 0, 'applied': {}, 'pending': {}}
    # Install-wide on purpose: the nightly job runs the schedule for every company, each scoped to itself below.
    for cid in Company.objects.order_by('id').values_list('id', flat=True):
        out['companies'] += 1
        try:
            with transaction.atomic():
                r = run_company(str(cid), today)
        except Exception as e:  # noqa: BLE001 - one company's failure never stops the others
            log.exception('retention run failed for company %s', cid)
            out['failed'] += 1
            try:
                with transaction.atomic():
                    _alert(str(cid), e)
            except Exception:  # noqa: BLE001
                log.exception('could not send the retention failure alert for company %s', cid)
            continue
        if any(any(v.values()) for v in r['applied'].values()):
            out['applied'][str(cid)] = r['applied']
        if r['pending']:
            out['pending'][str(cid)] = r['pending']
    return out
