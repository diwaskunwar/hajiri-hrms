"""Clock-in and clock-out reminders (push, with the in-app notice).

Every five minutes, for each company: people on a working day (not on leave, a holiday or their day off) whose shift
started more than `clockInReminderMin` minutes ago and who have not clocked in get "Did you forget to clock in?";
people who clocked in but have no punch since their shift ended `clockOutReminderMin` minutes ago get "Did you forget
to clock out?". At most one of each per person per day; quiet hours of the notification policy still apply to push.
Shifts that run past midnight are left out of the clock-out reminder (their end is on the next day).
"""
from __future__ import annotations

from datetime import datetime, timedelta

from django.db.models import OuterRef, Subquery

from hajiri.core.clock import NPT, npt_today
from hajiri.db.models import AppUser, Company, Employee, NotificationOutbox, PunchEvent, Shift, ShiftAssignment
from hajiri.worker.registry import periodic_job

IN, OUT = 'clock.in_reminder', 'clock.out_reminder'


def _policy(company_id: str) -> dict:
    from hajiri.company_settings.service import get_setting, parse_setting
    return get_setting(company_id, 'notifications.policy') or parse_setting('notifications.policy', {})


def _already(company_id: str, template: str, day: str) -> set[str]:
    return {str(u) for u in NotificationOutbox.objects.for_company(company_id)
            .filter(template=template, payload__date=day).values_list('user_id', flat=True)}


def _shifts_today(company_id: str, day) -> dict[str, tuple]:
    """employee id -> (start, end) of their shift today."""
    times = {str(i): (s, e) for i, s, e in Shift.objects.for_company(company_id).values_list('id', 'start_time', 'end_time')}
    out = {}
    for emp, shift in (ShiftAssignment.objects.for_company(company_id).filter(valid__contains=day)
                       .values_list('employee_id', 'shift_id')):
        if str(shift) in times:
            out[str(emp)] = times[str(shift)]
    return out


def remind_company(company_id: str, now: datetime | None = None) -> dict:
    from hajiri.notifications.service import missing_punch, notify
    now = now or datetime.now(NPT)
    day = now.date()
    iso = day.isoformat()
    pol = _policy(company_id)
    in_min, out_min = int(pol.get('clockInReminderMin', 15)), int(pol.get('clockOutReminderMin', 30))
    shifts = _shifts_today(company_id, day)
    users = {str(e): str(u) for e, u in AppUser.objects.for_company(company_id).filter(status='active', employee_id__isnull=False)
             .values_list('employee_id', 'id')}
    sent = {'in': 0, 'out': 0}

    def at(t):
        return datetime.combine(day, t, tzinfo=NPT)

    if in_min:
        done = _already(company_id, IN, iso)
        for emp in missing_punch(company_id, iso).values_list('id', flat=True):
            emp, user = str(emp), users.get(str(emp))
            if not user or user in done or emp not in shifts:
                continue
            start = at(shifts[emp][0])
            if start + timedelta(minutes=in_min) <= now < start + timedelta(hours=4):
                notify(company_id=company_id, user_id=user, template=IN, title='Did you forget to clock in?',
                       body=f"Your shift started at {shifts[emp][0].strftime('%H:%M')}. Clock in now, or ask for a fix if you are working.",
                       payload={'date': iso})
                sent['in'] += 1
    if out_min:
        done = _already(company_id, OUT, iso)
        last = (PunchEvent.objects.for_company(company_id).filter(employee=OuterRef('pk'), local_date=day).order_by('-punched_at')
                .values('punched_at')[:1])
        rows = (Employee.objects.for_company(company_id).filter(status=Employee.Status.ACTIVE, pk__in=list(shifts))
                .annotate(last=Subquery(last)).exclude(last__isnull=True).values_list('id', 'last'))
        for emp, last_at in rows:
            emp, user = str(emp), users.get(str(emp))
            start_t, end_t = shifts[emp]
            if not user or user in done or end_t <= start_t:
                continue
            end = at(end_t)
            if end + timedelta(minutes=out_min) <= now < end + timedelta(hours=4) and last_at < end:
                notify(company_id=company_id, user_id=user, template=OUT, title='Did you forget to clock out?',
                       body=f"Your shift ended at {end_t.strftime('%H:%M')}. Clock out now so your hours count.",
                       payload={'date': iso})
                sent['out'] += 1
    return sent


@periodic_job('clockReminders', every_seconds=300)
def clock_reminders(now: datetime | None = None) -> dict:
    """Every 5 minutes (the worker passes the time, like every periodic job)."""
    now = now.astimezone(NPT) if now else None
    total = {'in': 0, 'out': 0}
    for cid in Company.objects.values_list('id', flat=True):
        r = remind_company(str(cid), now)
        total['in'] += r['in']
        total['out'] += r['out']
    return total
