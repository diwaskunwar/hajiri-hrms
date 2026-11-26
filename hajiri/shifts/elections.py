"""
Optional holidays per employee (B10).

An optional holiday (Jitiya, Mohammad Jayanti, a community festival, ...) is a holiday only for the employees who
elect it. An employee elects the days they observe for today or later; HR (or an attendance admin) can also record an
election for an earlier day. Nobody changes an election for a day whose attendance is locked by payroll: that day is
corrected through payroll instead. Elections are withdrawn, never deleted, and every change is audited. Religion is
never asked or stored: the employee elects a day, not a faith.

The rule that applies an election is shifts/holiday_rules.py; each change recomputes the employee's day.
"""
from __future__ import annotations

from datetime import date, timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

from engines.bs_calendar import ad_to_bs, format_bs

from hajiri.attendance.service import enqueue_recompute, is_attendance_locked, recompute_queued_for
from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, assert_manages, has_module, has_role
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.db.models import Employee, Holiday, HolidayElection

from .holiday_rules import HOLIDAY_FIELDS, holiday_map, in_force
from .serializers import ElectionIn, ElectionQueryIn

MAX_RANGE_DAYS = 400


def _hr(user: AuthUser) -> bool:
    return has_role(user, 'hr') or has_module(user, 'attendance')


ONLY_SELF_OR_HR = 'Only the employee or HR can change this.'


def _self_or_hr(user: AuthUser, employee_id: str, message: str = ONLY_SELF_OR_HR) -> None:
    """Elections are the employee's and HR's business. Observing a festival can reveal a religious belief, so a manager
    sees only that the person is off (attendance, leave, calendars), never which optional holiday they take."""
    if not (_hr(user) or user.employee_id == employee_id):
        raise ForbiddenError(message)


def _employee_id(user: AuthUser, given) -> str:
    eid = str(given) if given else user.employee_id
    if not eid:
        raise BadRequestError('employeeId is required: this account is not linked to an employee record')
    return str(eid)


def _may_change(user: AuthUser, employee_id: str, day: date) -> tuple[bool, str | None]:
    """Whether the caller may elect or withdraw this employee's optional holiday on `day`, and why not."""
    if not (_hr(user) or user.employee_id == employee_id):
        return False, ONLY_SELF_OR_HR
    if not _hr(user) and day < npt_today():
        return False, 'The day has passed; ask HR to record it.'
    if is_attendance_locked(employee_id, day.isoformat()):
        return False, 'Attendance for this day is locked by payroll.'
    return True, None


def options(user: AuthUser, query: dict) -> dict:
    """GET /shifts/holiday-elections?employeeId=&from=&to=: the optional holidays one employee can take in the range
    (default: a year from today), each with whether they elected it and whether the caller may change that."""
    q = plain(validate(ElectionQueryIn, query))
    eid = _employee_id(user, q.get('employeeId'))
    assert_manages(user, eid, 'attendance')
    _self_or_hr(user, eid, 'Only the employee or HR can see which optional holidays someone takes.')
    lo = date.fromisoformat(q['from']) if q.get('from') else npt_today()
    hi = date.fromisoformat(q['to']) if q.get('to') else lo + timedelta(days=365)
    if hi < lo or (hi - lo).days > MAX_RANGE_DAYS:
        raise BadRequestError(f'range must be 1 to {MAX_RANGE_DAYS} days')
    emp = Employee.objects.for_company(user.company_id).filter(pk=eid).values('id', 'gender').first()
    found = holiday_map(user.company_id, [emp], lo, hi, include_unelected=True)
    rows = [r for (_e, _d), group in sorted(found.items()) for r in group if r['optional']]
    election_of = dict(HolidayElection.objects.for_company(user.company_id)
                       .filter(employee_id=eid, withdrawn_at__isnull=True, holiday_id__in=[r['id'] for r in rows])
                       .values_list('holiday_id', 'id'))
    out = []
    for r in rows:
        ok, why = _may_change(user, eid, date.fromisoformat(r['local_date']))
        election = election_of.get(r['id'])
        out.append({'holidayId': str(r['id']), 'localDate': r['local_date'], 'bsDate': format_bs(ad_to_bs(r['local_date'])),
                    'nameEn': r['name_en'], 'nameNe': r['name_ne'], 'genderScope': r['gender_scope'],
                    'elected': r['elected'], 'electionId': str(election) if election else None,
                    'canChange': ok, 'reason': why})
    return {'employeeId': eid, 'from': lo.isoformat(), 'to': hi.isoformat(), 'holidays': out}


def _recompute(employee_id: str, day: str) -> int:
    enqueue_recompute([(employee_id, day)], 'holiday_election')
    return 1


def elect(user: AuthUser, body: dict) -> dict:
    """POST /shifts/holiday-elections {employeeId?, holidayId}: the employee takes this optional holiday."""
    b = plain(validate(ElectionIn, body))
    eid = _employee_id(user, b.get('employeeId'))
    assert_manages(user, eid, 'attendance')
    _self_or_hr(user, eid)
    cid = user.company_id
    with transaction.atomic():
        hol = Holiday.objects.for_company(cid).filter(pk=b['holidayId']).values(*HOLIDAY_FIELDS).first()
        if not hol:
            raise NotFoundError('holiday not found')
        if not hol['optional']:
            raise BadRequestError('only an optional holiday can be elected; this one applies to everyone it covers')
        if not in_force(Holiday.objects.for_company(cid).filter(pk=hol['id'])).exists():
            raise BadRequestError('this holiday is cancelled or its calendar is not published yet')
        emp = Employee.objects.for_company(cid).filter(pk=eid).values('id', 'gender', 'disability').first()
        day = hol['local_date']
        open_to = holiday_map(cid, [emp], day, day, include_unelected=True, holidays=[hol])
        if not open_to.get((eid, day.isoformat())):
            raise BadRequestError('this holiday is not for this employee (another branch or place, or women only)')
        ok, why = _may_change(user, eid, hol['local_date'])
        if not ok:
            raise ConflictError(why) if 'locked' in why or 'passed' in why else ForbiddenError(why)
        try:
            with transaction.atomic():
                row = HolidayElection.objects.create(company_id=cid, employee_id=eid, holiday_id=hol['id'],
                                                     created_by_id=user.id)
        except IntegrityError:
            raise ConflictError('this holiday is already elected') from None
        audit('create', 'holiday_election', actor_id=user.id, row_id=row.id,
              after={'employeeId': eid, 'holidayId': str(hol['id']), 'localDate': hol['local_date'].isoformat(),
                     'nameEn': hol['name_en']})
        queued = _recompute(eid, hol['local_date'].isoformat())
    recompute_queued_for(eid)
    return {'id': str(row.id), 'recomputeQueued': queued}


def withdraw(user: AuthUser, election_id: str) -> dict:
    """DELETE /shifts/holiday-elections/<id>: the employee no longer takes the holiday (kept, marked withdrawn)."""
    pk = parse_uuid(election_id)
    cid = user.company_id
    with transaction.atomic():
        row = (HolidayElection.objects.for_company(cid).select_for_update(of=('self',)).filter(pk=pk, withdrawn_at__isnull=True)
               .values('id', 'employee_id', 'holiday_id', 'holiday__local_date', 'holiday__name_en').first())
        if not row:
            raise NotFoundError('election not found')
        eid = str(row['employee_id'])
        assert_manages(user, eid, 'attendance')
        _self_or_hr(user, eid)
        day = row['holiday__local_date']
        ok, why = _may_change(user, eid, day)
        if not ok:
            raise ConflictError(why) if 'locked' in why or 'passed' in why else ForbiddenError(why)
        HolidayElection.objects.for_company(cid).filter(pk=pk).update(withdrawn_at=timezone.now(), withdrawn_by_id=user.id)
        audit('withdraw', 'holiday_election', actor_id=user.id, row_id=pk,
              before={'employeeId': eid, 'holidayId': str(row['holiday_id']), 'localDate': day.isoformat(),
                      'nameEn': row['holiday__name_en']},
              after={'withdrawn': True})
        queued = _recompute(eid, day.isoformat())
    recompute_queued_for(eid)
    return {'ok': True, 'recomputeQueued': queued}


def electors(user: AuthUser, holiday_id: str) -> dict:
    """GET /shifts/holidays/<id>/elections: who elected an optional holiday (HR and attendance admins)."""
    if not _hr(user):
        raise ForbiddenError('requires role hr or attendance_admin')
    hid = parse_uuid(holiday_id)
    if not Holiday.objects.for_company(user.company_id).filter(pk=hid).exists():
        raise NotFoundError('holiday not found')
    rows = (HolidayElection.objects.for_company(user.company_id).filter(holiday_id=hid, withdrawn_at__isnull=True)
            .order_by('employee__emp_code').values('id', 'employee_id', 'employee__emp_code', 'employee__name_en', 'created_at'))
    return {'holidayId': str(hid), 'elections': [
        {'id': str(r['id']), 'employeeId': str(r['employee_id']), 'empCode': r['employee__emp_code'],
         'nameEn': r['employee__name_en'], 'createdAt': r['created_at'].isoformat()} for r in rows]}
