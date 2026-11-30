"""
Scheduled reports: a saved report (or a ready-made one, see builtin.py) sent automatically every day, every week (on a chosen weekday) or every month (on a
chosen day, 1 to 28, or the last day), to chosen people in the company.

Each morning the worker runs the schedules that are due, as the person who set them up (with their access at that
time: someone who is no longer HR stops their schedules). The result is kept as a CSV file and each recipient gets a
notification with a link to download it from the Reports page. A run that fails is noted on the schedule, which tries
again next time.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

from django.db import transaction
from django.db.models import F
from django.db.models.functions import Now

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, company_id_of, has_role
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError, ForbiddenError, NotFoundError
from hajiri.core.users import company_users
from hajiri.db.models import ReportSchedule, SavedReport
from hajiri.notifications.service import notify

from . import builtin as ready

log = logging.getLogger('hajiri.reports')
F_ = ReportSchedule.Frequency
WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday']


def next_date(frequency: str, weekday: int | None, day_of_month: int | None, after: date) -> date:
    """The first day strictly after `after` that the schedule runs on."""
    d = after + timedelta(days=1)
    if frequency == F_.DAILY:
        return d
    if frequency == F_.WEEKLY:
        while d.isoweekday() % 7 != weekday:
            d += timedelta(days=1)
        return d
    if day_of_month == 0:                       # the last day of the month
        while (d + timedelta(days=1)).month == d.month:
            d += timedelta(days=1)
        return d
    while d.day != day_of_month:
        d += timedelta(days=1)
    return d


def describe(frequency: str, weekday: int | None, day_of_month: int | None) -> str:
    if frequency == F_.DAILY:
        return 'Every day'
    if frequency == F_.WEEKLY:
        return f'Every {WEEKDAYS[weekday]}'
    if day_of_month == 0:
        return 'Every month on the last day'
    return f'Every month on day {day_of_month}'


def _need_hr(user: AuthUser) -> str:
    if not has_role(user, 'hr'):
        raise ForbiddenError('Scheduled reports are set up by HR.')
    return company_id_of(user)


def _name(s: dict) -> str:
    return ready.label(s['builtin']) if s['builtin'] else s['report_name']


def _row(s: dict, names: dict) -> dict:
    return {'id': str(s['id']), 'reportId': str(s['report_id']) if s['report_id'] else None, 'builtin': s['builtin'],
            'report': _name(s), 'readyMade': bool(s['builtin']), 'frequency': s['frequency'],
            'weekday': s['weekday'], 'dayOfMonth': s['day_of_month'], 'when': describe(s['frequency'], s['weekday'], s['day_of_month']),
            'recipients': [{'id': str(r), 'name': names.get(str(r), 'Someone')} for r in s['recipients']],
            'nextRunOn': s['next_run_on'].isoformat(), 'lastRunAt': s['last_run_at'].isoformat() if s['last_run_at'] else None,
            'hasFile': bool(s['last_file_id']), 'lastError': s['last_error'], 'active': s['active']}


FIELDS = ('id', 'report_id', 'builtin', 'frequency', 'weekday', 'day_of_month', 'recipients', 'next_run_on', 'last_run_at', 'last_file_id',
          'last_error', 'active')


def list_schedules(user: AuthUser) -> dict:
    cid = _need_hr(user)
    people = company_users(cid)
    names = {str(u['id']): u['name'] for u in people}
    rows = ReportSchedule.objects.for_company(cid).order_by('created_at').values(*FIELDS, report_name=F('report__name'))
    reports = SavedReport.objects.for_company(cid)
    return {'schedules': sorted((_row(s, names) for s in rows), key=lambda r: r['report'].lower()),
            'reports': [{'value': str(r['id']), 'label': r['name']} for r in reports.order_by('name').values('id', 'name')],
            'readyMade': ready.choices(),
            'people': [{'value': str(u['id']), 'label': u['name']} for u in people]}


def save(user: AuthUser, b: dict, schedule_id: str | None = None) -> dict:
    cid = _need_hr(user)
    report_id, key = b.get('reportId'), b.get('builtin') or None
    if bool(report_id) == bool(key):
        raise BadRequestError('choose one report')
    if key and key not in ready.BUILTIN:
        raise NotFoundError('report not found')
    if report_id and not SavedReport.objects.for_company(cid).filter(pk=report_id).exists():
        raise NotFoundError('report not found')
    allowed = {str(u['id']) for u in company_users(cid)}
    recipients = list(dict.fromkeys(str(r) for r in b['recipients']))
    if not recipients or any(r not in allowed for r in recipients):
        raise BadRequestError('choose people who work in this company')
    freq = b['frequency']
    weekday = b.get('weekday') if freq == F_.WEEKLY else None
    dom = b.get('dayOfMonth') if freq == F_.MONTHLY else None
    if freq == F_.WEEKLY and weekday is None:
        raise BadRequestError('choose the day of the week')
    if freq == F_.MONTHLY and dom is None:
        raise BadRequestError('choose the day of the month (1 to 28, or the last day)')
    nxt = next_date(freq, weekday, dom, npt_today() - timedelta(days=1))
    fields = {'report_id': report_id, 'builtin': key, 'frequency': freq, 'weekday': weekday, 'day_of_month': dom, 'recipients': recipients,
              'next_run_on': nxt, 'active': b.get('active', True)}
    with transaction.atomic():
        if schedule_id:
            if not ReportSchedule.objects.for_company(cid).filter(pk=schedule_id).update(**fields, last_error=None):
                raise NotFoundError('schedule not found')
            sid = schedule_id
        else:
            sid = str(ReportSchedule.objects.create(company_id=cid, created_by_id=user.id, **fields).pk)
        audit('update' if schedule_id else 'create', 'report_schedule', actor_id=user.id, row_id=sid,
              after={'report': key or str(report_id), 'frequency': freq, 'recipients': len(recipients)})
    return list_schedules(user)


def delete(user: AuthUser, schedule_id: str) -> dict:
    cid = _need_hr(user)
    with transaction.atomic():
        n, _ = ReportSchedule.objects.for_company(cid).filter(pk=schedule_id).delete()
        if not n:
            raise NotFoundError('schedule not found')
        audit('delete', 'report_schedule', actor_id=user.id, row_id=schedule_id)
    return list_schedules(user)


def sent_to_me(user: AuthUser) -> dict:
    """Reports that are sent to this person and have a copy ready."""
    cid = company_id_of(user)
    rows = (ReportSchedule.objects.for_company(cid).filter(recipients__contains=[user.id], last_file__isnull=False)
            .order_by('created_at').values('id', 'builtin', 'last_run_at', 'frequency', 'weekday', 'day_of_month',
                                           report_name=F('report__name')))
    return {'reports': [{'id': str(r['id']), 'name': _name(r), 'when': describe(r['frequency'], r['weekday'], r['day_of_month']),
                         'lastRunAt': r['last_run_at'].isoformat() if r['last_run_at'] else None} for r in rows]}


def latest_file(user: AuthUser, schedule_id: str) -> dict:
    """The newest result, for a recipient or HR."""
    from hajiri.files.store import read_file
    cid = company_id_of(user)
    s = ReportSchedule.objects.for_company(cid).filter(pk=schedule_id).values('recipients', 'last_file_id').first()
    if not s or not s['last_file_id']:
        raise NotFoundError('no report file yet')
    if not has_role(user, 'hr') and user.id not in {str(r) for r in s['recipients']}:
        raise ForbiddenError('this report was not sent to you')
    return read_file(cid, str(s['last_file_id']))


def run_one(schedule_id: str, today: date | None = None) -> bool:
    """Run one schedule now (the worker, or HR's "send now"). Returns whether it produced a file."""
    from hajiri.core.auth import _user_in
    from hajiri.db.models import AppUser
    from hajiri.files.store import ParsedFile, save_file
    from hajiri.reports.service import run_saved
    today = today or npt_today()
    s = ReportSchedule.objects.filter(pk=schedule_id).values(*FIELDS, 'company_id', 'created_by_id',  # worker: every company
                                                             report_name=F('report__name')).first()
    if not s:
        return False
    cid = str(s['company_id'])
    nxt = next_date(s['frequency'], s['weekday'], s['day_of_month'], today)
    try:
        owner = AppUser.objects.get(pk=s['created_by_id'])
        actor = _user_in(owner, cid)
        if not actor or str(actor.company_id) != cid:
            raise ForbiddenError('the person who set this up no longer works in this company')
        if s['builtin']:
            data, _ = ready.run_csv(actor, s['builtin'], s['frequency'], today)
        else:
            res = run_saved(actor, str(s['report_id']), csv=True)
            data = res.content if hasattr(res, 'content') else str(res).encode()
        name = _name(s)
        with transaction.atomic():
            f = save_file(company_id=cid, purpose='scheduled_report', filename=f"{name}-{today.isoformat()}.csv",
                          file=ParsedFile(mime='text/csv', data=data), uploaded_by=str(owner.pk),
                          attached_to=f"report_schedule:{s['id']}")
            ReportSchedule.objects.for_company(cid).filter(pk=s['id']).update(
                last_run_at=Now(), last_file_id=f['id'], last_error=None, next_run_on=nxt)
            for uid in s['recipients']:
                notify(company_id=cid, user_id=str(uid), template='reports.scheduled', title=f"Your report: {name}",
                       body='The latest copy is ready to download on the Reports page.', payload={'scheduleId': str(s['id'])})
        return True
    except Exception as e:  # noqa: BLE001 - a failing schedule is noted and retried, the others still run
        log.warning('scheduled report %s failed: %s', s['id'], e)
        ReportSchedule.objects.for_company(cid).filter(pk=s['id']).update(last_error=str(e)[:300], next_run_on=nxt)
        return False


def run_due(now=None) -> dict:
    today = npt_today()
    ids = list(ReportSchedule.objects.filter(active=True, next_run_on__lte=today).values_list('id', flat=True))  # worker
    sent = sum(1 for i in ids if run_one(str(i), today))
    return {'due': len(ids), 'sent': sent}
