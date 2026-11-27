"""
Shifts, holidays, geofence locations, the UI calendar, rosters and shift assignments. Every function takes the signed-in
user and a body or query in the TS (camelCase)
shape, checks roles, company and manager scope as the TS route did, and returns what the route answered.

Every query is scoped to the ACTIVE company (`Model.objects.for_company(user.company_id)`): ids of another company
are simply not found. Bodies are validated with the serializers in serializers.py (the zod schemas).

Pages, HTMX views, the JSON API (api.py) and other slices call these:

- list_shifts(company_id) / shifts(user)       every signed-in user (GET /shifts)
- holidays(user, query)                        GET /shifts/holidays
- calendar(user, {from, to, employeeId?})      GET /shifts/calendar: days with BS date, weekly off and holidays
- roster(user, {from, to, branchId?})          GET /shifts/roster
"""
from __future__ import annotations

from datetime import date, timedelta

from django.contrib.postgres.fields import DateRangeField
from django.db import transaction
from django.db.backends.postgresql.psycopg_any import DateRange
from django.db.models import BooleanField, Count, Exists, ExpressionWrapper, F, Func, OuterRef, Q, TextField, Value
from django.db.models.functions import Cast

from engines.bs_calendar import weekday_of

from hajiri.attendance.service import date_range, enqueue_recompute
from hajiri.attendance.weekly_off import weekly_offs
from hajiri.core.audit import audit
from hajiri.core.auth import MODULE_ROLES, AuthUser, assert_not_self, has_module, has_role, manages
from hajiri.core.bsdate import bs_range
from hajiri.core.clock import npt_today
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.db.models import (
    AttendanceDay, Branch, BsCalendar, Employee, EmployeeAssignment, Location, Roster, Shift, ShiftAssignment, ShiftSwap,
)
from hajiri.notifications.service import notify, user_id_for_employee
# The TS shifts routes used the workflow helper (assertManages): 'not allowed to act for this employee'.
from hajiri.workflow.service import assert_manages

from . import holidays as holiday_admin
from .holiday_rules import candidate_holidays, holiday_map
from .serializers import (
    AssignIn, CalendarQueryIn, CopyWeekIn, LocationIn, PublishIn, RosterDeleteIn, RosterPutIn, RosterQueryIn, ShiftIn,
)

ACTIVE = Employee.Status.ACTIVE

# ---------------------------------------------------------------- access helpers


def _require(user: AuthUser, *roles: str) -> None:
    if not has_role(user, *roles):
        raise ForbiddenError(f'requires role {" or ".join(roles)}')


def _require_module(user: AuthUser, module: str) -> None:
    _require(user, *MODULE_ROLES[module])


def _company_of(user: AuthUser) -> str:
    if not user or not user.company_id:
        raise ForbiddenError('user is not attached to a company')
    return str(user.company_id)


def _iso(v) -> str:
    return v.isoformat() if isinstance(v, date) else str(v)[:10]


def _day(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def _today() -> str:
    return npt_today().isoformat()


def _assert_branch(company_id: str | None, branch_id: str | None) -> None:
    """A branch id from the body must belong to the caller's company."""
    if branch_id and not Branch.objects.for_company(company_id).filter(pk=branch_id).exists():
        raise NotFoundError('branch not found')


def _changes(b: dict, columns: list[tuple[str, str]], nullable: tuple[str, ...] = ()) -> dict:
    """PATCH: the columns of the keys that were sent with a value (null keeps the column, as coalesce() did), plus
    the `nullable` keys, which are written whenever they are present (null clears them)."""
    out = {col: b[k] for k, col in columns if b.get(k) is not None}
    out.update({col: b[k] for k, col in columns if k in nullable and k in b})
    return out


# ---------------------------------------------------------------- holidays

# Adding, changing and cancelling holidays, with their calendar, source and scope, is holidays.py.
# One holiday in GET /shifts/calendar: the TS keys, plus whether it is a day off for the person (applies), whether they
# elected it (an optional holiday) and its status (a provisional holiday is shown as such).
CALENDAR_HOLIDAY_KEYS = ('local_date', 'name_en', 'name_ne', 'gender_scope', 'optional', 'branch_id', 'applies', 'elected',
                         'status')
#: An optional holiday a person takes, as their manager's view of that person's calendar shows it: a day off, not which
#: holiday (observing a festival can reveal a religious belief). Optional holidays they do not take are left out.
DAY_OFF = {'name_en': 'Day off', 'name_ne': 'बिदा', 'gender_scope': 'all', 'optional': False, 'branch_id': None,
           'elected': False}


def _without_elections(rows: list[dict]) -> list[dict]:
    return [r if not r['optional'] else {**r, **DAY_OFF} for r in rows if not r['optional'] or r['applies']]


def holidays(user: AuthUser, query: dict | None = None) -> list[dict]:
    return holiday_admin.list_holidays(user, query)


def get_holiday(user: AuthUser, holiday_id: str) -> dict:
    return holiday_admin.get_holiday(user, holiday_id)


def create_holiday(user: AuthUser, body: dict) -> dict:
    return holiday_admin.create_holiday(user, body)


def update_holiday(user: AuthUser, holiday_id: str, body: dict) -> dict:
    return holiday_admin.update_holiday(user, holiday_id, body)


def delete_holiday(user: AuthUser, holiday_id: str, body: dict | None = None) -> dict:
    """Cancels the holiday (the row is kept)."""
    return holiday_admin.cancel_holiday(user, holiday_id, body)


def import_default_holidays(user: AuthUser, body: dict) -> dict:
    """POST /shifts/holidays/import-default {bsYear}: add the official list's holidays the company does not have yet
    (holidays.py; the list and its sources are holiday_catalog.py)."""
    return holiday_admin.import_defaults(user, body)


# ---------------------------------------------------------------- locations (mobile geofence)

_LOCATION_COLUMNS = [('name', 'name'), ('lat', 'lat'), ('lng', 'lng'), ('radiusM', 'radius_m'), ('branchId', 'branch_id')]


def locations(user: AuthUser) -> list[dict]:
    return list(Location.objects.for_company(user.company_id).order_by('name', 'id')
                .values('id', 'branch_id', 'name', 'lat', 'lng', 'radius_m'))


def create_location(user: AuthUser, body: dict) -> dict:
    _require_module(user, 'attendance')
    b = plain(validate(LocationIn, body))
    with transaction.atomic():
        _assert_branch(user.company_id, b.get('branchId'))
        loc = Location.objects.create(company_id=user.company_id, branch_id=b.get('branchId'), name=b['name'], lat=b['lat'],
                                      lng=b['lng'], radius_m=b['radiusM'])
        audit('create', 'location', actor_id=user.id, row_id=loc.id, after=b)
    return {'id': str(loc.id)}


def update_location(user: AuthUser, location_id: str, body: dict) -> dict:
    _require_module(user, 'attendance')
    lid = parse_uuid(location_id)
    b = plain(validate(LocationIn, body, partial=True))
    with transaction.atomic():
        _assert_branch(user.company_id, b.get('branchId'))
        found = Location.objects.for_company(user.company_id).filter(pk=lid)
        changes = _changes(b, _LOCATION_COLUMNS, nullable=('branchId',))
        if not (found.update(**changes) if changes else found.exists()):
            raise NotFoundError('location not found')
        audit('update', 'location', actor_id=user.id, row_id=lid, after=b)
    return {'ok': True}


def delete_location(user: AuthUser, location_id: str) -> dict:
    _require_module(user, 'attendance')
    lid = parse_uuid(location_id)
    with transaction.atomic():
        deleted, _ = Location.objects.for_company(user.company_id).filter(pk=lid).delete()
        if not deleted:
            raise NotFoundError('location not found')
        audit('delete', 'location', actor_id=user.id, row_id=lid)
    return {'ok': True}


# ---------------------------------------------------------------- calendar for the UI (holidays + weekly offs)

def calendar(user: AuthUser, query: dict) -> dict:
    """{'days': [{date, bsDate, weekday, weeklyOff, holidays: [{local_date, name_en, name_ne, gender_scope, optional,
    branch_id, applies, elected, status}]}]}"""
    q = plain(validate(CalendarQueryIn, query))
    if q['to'] < q['from'] or (date.fromisoformat(q['to']) - date.fromisoformat(q['from'])).days >= 400:
        raise BadRequestError('range must be 1 to 400 days')
    dates = date_range(q['from'], q['to'])
    emp = None
    if q.get('employeeId'):
        emp = Employee.objects.for_company(user.company_id).filter(pk=q['employeeId']).values('weekly_off_days', 'gender').first()
        if not emp:
            raise NotFoundError('employee not found')
        assert_manages(user, q['employeeId'], 'attendance')  # self, their manager or HR only
        weekly_off_days = sorted(emp['weekly_off_days'] or [])
        # One person's days off follow their roster first, then their weekly-off weekdays (attendance/weekly_off.py).
        off = weekly_offs([q['employeeId']], dates, weekly_off_days={q['employeeId']: weekly_off_days})
        is_off = {d: off[(q['employeeId'], d)] for d in dates}
    else:
        weekly_off_days = _shared_weekly_off_days(user)
        is_off = {d: weekday_of(d) in weekly_off_days for d in dates}
    by_day: dict[str, list[dict]] = {}
    if emp is not None:
        # One person's calendar shows the holidays that apply to them, by the attendance engine's rule
        # (shifts/holiday_rules.py): company-wide or their branch on that day, for everyone or their gender, and an
        # optional holiday when they elected it. Optional ones they could still elect stay, flagged (applies false).
        found = holiday_map(user.company_id, [{'id': q['employeeId'], 'gender': emp['gender']}], q['from'], q['to'],
                            include_unelected=True)
        # Which optional holidays someone takes is theirs and HR's to see; their manager sees a day off.
        sees_elections = user.employee_id == q['employeeId'] or has_role(user, 'hr') or has_module(user, 'attendance')
        for (_e, d), rows in sorted(found.items()):
            shown = [{k: r[k] for k in CALENDAR_HOLIDAY_KEYS} for r in rows]
            by_day[d] = shown if sees_elections else _without_elections(shown)
    else:
        # The company or team calendar lists every holiday; `applies` is true when it is a day off for everyone it
        # covers (an optional one is a day off only for those who elect it).
        for h in (candidate_holidays(user.company_id, q['from'], q['to']).order_by('local_date', 'id')
                  .values('local_date', 'name_en', 'name_ne', 'gender_scope', 'optional', 'branch_id', 'status')):
            row = {**h, 'local_date': _iso(h['local_date']), 'applies': not h['optional'], 'elected': False}
            by_day.setdefault(row['local_date'], []).append(row)
    bs = {_iso(ad): b for ad, b in BsCalendar.objects.filter(ad_date__range=(q['from'], q['to'])).values_list('ad_date', 'bs_date')}
    return {'days': [{'date': d, 'bsDate': bs.get(d), 'weekday': weekday_of(d), 'weeklyOff': is_off[d],
                      'holidays': by_day.get(d, [])} for d in dates],
            'weeklyOffDays': weekly_off_days}


def _shared_weekly_off_days(user: AuthUser) -> list[int]:
    """The weekdays that are a weekly off for every active employee this user's calendar covers (the company for HR,
    a manager's team), from their weekly-off settings: what a team or company calendar can shade as a day off for
    everyone. Saturday (Nepal's public weekly holiday) when there is nobody to go by."""
    people = Employee.objects.for_company(user.company_id).filter(status=ACTIVE)
    if not has_module(user, 'attendance') and user.employee_id:
        people = people.filter(manages(user.employee_id) | Q(pk=user.employee_id))
    shared = None
    for days in people.values_list('weekly_off_days', flat=True).distinct():
        shared = set(days or []) if shared is None else shared & set(days or [])
        if not shared:
            break
    return [6] if shared is None else sorted(shared)


# ---------------------------------------------------------------- roster

def _roster_roles(user: AuthUser) -> None:
    _require(user, *MODULE_ROLES['attendance'], 'manager')


OWN_ROSTER = 'someone else must change your own roster (your manager or HR)'


def _manageable(user: AuthUser, employee_ids: set[str]) -> set[str]:
    """Which of these employees (already known to be in the active company) the user may roster: HR and admin every
    one, a manager the people they manage today. Nobody rosters themselves (a day rostered off is never
    loss of pay), administrators and HR included."""
    others = set(employee_ids) - ({user.employee_id} if user.employee_id else set())
    if has_role(user, 'hr'):
        return others
    if has_role(user, 'manager') and user.employee_id and others:
        return {str(i) for i in Employee.objects.filter(pk__in=others).filter(manages(user.employee_id)).values_list('id', flat=True)}
    return set()


def _team_rosters(user: AuthUser, *, include_self: bool = False):
    """Roster cells of the active company; for a line manager (no attendance module) only the people they manage
    today (and, with include_self, their own row)."""
    qs = Roster.objects.for_company(user.company_id)
    if has_module(user, 'attendance'):
        return qs
    mine = manages(user.employee_id, F('employee_id'))
    return qs.filter(mine | Q(employee_id=user.employee_id) if include_self else mine)


def _locked_days(company_id: str, pairs) -> set[tuple[str, str]]:
    """The (employee_id, 'YYYY-MM-DD') pairs of the company whose newest attendance version is locked by payroll
    (v_attendance_latest with locked_at set), in one query."""
    pairs = {(str(e), _iso(d)) for e, d in pairs}
    if not pairs:
        return set()
    newer = AttendanceDay.objects.filter(employee_id=OuterRef('employee_id'), local_date=OuterRef('local_date'), version__gt=OuterRef('version'))
    locked = (AttendanceDay.objects.for_company(company_id).filter(employee_id__in={e for e, _ in pairs}, local_date__in={d for _, d in pairs}, locked_at__isnull=False)
              .exclude(Exists(newer)).values_list('employee_id', 'local_date'))
    return {(str(e), _iso(d)) for e, d in locked} & pairs


def _upsert_cells(cells: dict[tuple[str, str], str | None], source: str = Roster.Source.MANUAL) -> None:
    """INSERT ... ON CONFLICT (employee_id, local_date) DO UPDATE SET shift_id, source. A cell set here by hand is
    'manual', so re-applying a rotation (workforce/rotation.py, source 'pattern') leaves it alone."""
    Roster.objects.bulk_create([Roster(employee_id=e, local_date=d, shift_id=s, source=source) for (e, d), s in cells.items()],
                               update_conflicts=True, unique_fields=['employee', 'local_date'], update_fields=['shift', 'source'])


def roster(user: AuthUser, query: dict) -> dict:
    """Line managers roster their own reports only (and themselves); HR sees the company."""
    _roster_roles(user)
    q = plain(validate(RosterQueryIn, query))
    today = npt_today()
    emps = Employee.objects.for_company(user.company_id).filter(status=ACTIVE)
    if q.get('branchId'):
        emps = emps.filter(Exists(EmployeeAssignment.objects.filter(employee=OuterRef('pk'), valid__contains=today, branch_id=q['branchId'])))
    if not has_module(user, 'attendance'):
        emps = emps.filter(manages(user.employee_id) | Q(pk=user.employee_id))
    default_shift = ShiftAssignment.objects.filter(employee=OuterRef('pk'), valid__contains=_day(q['from'])).values('shift_id')[:1]
    employees = list(emps.annotate(default_shift_id=default_shift).order_by('emp_code', 'id')
                     .values('id', 'emp_code', 'name_en', 'name_ne', 'weekly_off_days', 'default_shift_id'))
    cells = list(_team_rosters(user, include_self=True).filter(local_date__range=(q['from'], q['to']))
                 .values('employee_id', 'local_date', 'shift_id'))
    for e in employees:
        e['id'] = str(e['id'])
        e['default_shift_id'] = str(e['default_shift_id']) if e['default_shift_id'] else None
        e['weekly_off_days'] = list(e['weekly_off_days'] or [])
    for c in cells:
        c['employee_id'] = str(c['employee_id'])
        c['local_date'] = _iso(c['local_date'])
        c['shift_id'] = str(c['shift_id']) if c['shift_id'] else None
    return {'employees': employees, 'roster': cells}


def save_roster(user: AuthUser, body: dict) -> dict:
    """PUT /shifts/roster: upsert cells (shiftId null = rostered off). All or nothing."""
    _roster_roles(user)
    b = plain(validate(RosterPutIn, body))
    cid = user.company_id
    rows = b['rows']
    with transaction.atomic():
        # Three queries for the whole body (not three per employee); the checks still run row by row so the first
        # problem in body order is the one reported, as before.
        emp_ids = {r['employeeId'] for r in rows}
        known_emps = {str(i) for i in Employee.objects.for_company(cid).filter(pk__in=emp_ids).values_list('id', flat=True)}
        allowed = _manageable(user, known_emps)
        known_shifts = {str(i) for i in Shift.objects.for_company(cid).filter(pk__in={r['shiftId'] for r in rows if r['shiftId']})
                        .values_list('id', flat=True)}
        locked = _locked_days(cid, ((r['employeeId'], r['localDate']) for r in rows))
        for row in rows:
            if row['employeeId'] not in known_emps:
                raise NotFoundError(f"employee {row['employeeId']} not found")
            if row['employeeId'] == user.employee_id:
                raise ForbiddenError(OWN_ROSTER)
            if row['employeeId'] not in allowed:
                raise ForbiddenError('not allowed to act for this employee')
            if row['shiftId'] and row['shiftId'] not in known_shifts:
                raise NotFoundError(f"shift {row['shiftId']} not found")
            if (row['employeeId'], row['localDate']) in locked:
                raise ConflictError(f"attendance for {row['localDate']} is locked by payroll")
        _upsert_cells({(r['employeeId'], r['localDate']): r['shiftId'] for r in rows})   # a repeated cell: the last wins
        enqueue_recompute([(x['employeeId'], x['localDate']) for x in rows], 'roster_changed')
        audit('update', 'roster', actor_id=user.id, after={'rows': len(rows)})
    return {'upserted': len(rows)}


def clear_roster(user: AuthUser, body: dict) -> dict:
    """DELETE /shifts/roster: the cell goes back to the person's normal shift. Not for your own row, and not on a day
    payroll has locked."""
    _roster_roles(user)
    b = plain(validate(RosterDeleteIn, body))
    assert_manages(user, b['employeeId'], 'attendance')
    if b['employeeId'] == user.employee_id:
        raise ForbiddenError(OWN_ROSTER)
    if _locked_days(user.company_id, [(b['employeeId'], b['localDate'])]):
        raise ConflictError(f"attendance for {b['localDate']} is locked by payroll")
    with transaction.atomic():
        n, _ = Roster.objects.for_company(user.company_id).filter(employee_id=b['employeeId'], local_date=b['localDate']).delete()
        if n:
            enqueue_recompute([(b['employeeId'], b['localDate'])], 'roster_removed')
    return {'deleted': n or 0}


def copy_week(user: AuthUser, body: dict) -> dict:
    """Copy last week's roster rows onto the week starting weekStart ("copy last week")."""
    _roster_roles(user)
    b = plain(validate(CopyWeekIn, body))
    start = date.fromisoformat(b['weekStart'])
    with transaction.atomic():
        # Never your own row: HR and attendance users see the whole company here.
        src = list(_team_rosters(user).filter(local_date__gte=start - timedelta(days=7), local_date__lt=start)
                   .exclude(employee_id=user.employee_id).values_list('employee_id', 'local_date', 'shift_id'))
        targets = [(str(e), (d + timedelta(days=7)).isoformat(), s) for e, d, s in src]
        locked = _locked_days(user.company_id, ((e, d) for e, d, _ in targets))
        copy = {(e, d): s for e, d, s in targets if (e, d) not in locked}
        skipped = len(targets) - len(copy)
        if copy:
            _upsert_cells(copy)
        items = list(copy)
        enqueue_recompute(items, 'roster_copied')
        audit('copy_week', 'roster', actor_id=user.id, after={'weekStart': b['weekStart'], 'copied': len(items), 'skippedLocked': skipped})
    return {'copied': len(items), 'skippedLocked': skipped}


def publish_roster(user: AuthUser, body: dict) -> dict:
    """Publish: tell each rostered employee their shifts for the range. A line manager publishes only their own team."""
    _roster_roles(user)
    b = plain(validate(PublishIn, body))
    with transaction.atomic():
        per = list(_team_rosters(user).filter(local_date__range=(b['from'], b['to']))
                   .values('employee_id').annotate(n=Count('local_date')).order_by('employee_id'))
        for row in per:
            emp = str(row['employee_id'])
            notify(company_id=user.company_id, user_id=user_id_for_employee(emp), employee_id=emp, template='roster.published',
                   title='Roster published', body=f"Your shifts for {bs_range(b['from'], b['to'])} have been published ({row['n']} days).",
                   payload={'from': b['from'], 'to': b['to']}, channels=['push'])
        audit('publish', 'roster', actor_id=user.id, after=b)
    return {'notified': len(per)}


# ---------------------------------------------------------------- assignments

def assign_shift(user: AuthUser, body: dict) -> dict:
    """Effective-dated: the person's shift from `from` onwards; later assignments are replaced."""
    _require_module(user, 'attendance')
    b = plain(validate(AssignIn, body))
    assert_not_self(user, b['employeeId'], 'someone else must change your own shift')
    cid = user.company_id
    if not (Employee.objects.for_company(cid).filter(pk=b['employeeId']).exists()
            and Shift.objects.for_company(cid).filter(pk=b['shiftId']).exists()):
        raise NotFoundError('employee or shift not found')
    frm = date.fromisoformat(b['from'])
    with transaction.atomic():
        mine = ShiftAssignment.objects.for_company(cid).filter(employee_id=b['employeeId'])
        mine.filter(valid__startswith__gte=frm).delete()
        # The assignment running on `from` now ends the day before: daterange(lower(valid), from).
        mine.filter(valid__contains=frm, valid__startswith__lt=frm).update(
            valid=Func(Func(F('valid'), function='lower'), Value(frm), function='daterange', output_field=DateRangeField()))
        ShiftAssignment.objects.create(employee_id=b['employeeId'], shift_id=b['shiftId'], valid=DateRange(frm, None))
        audit('assign', 'shift_assignment', actor_id=user.id, row_id=b['employeeId'], after=b)
    today = _today()
    if b['from'] <= today:
        start = today if b['from'] < today else b['from']
        enqueue_recompute([(b['employeeId'], d) for d in date_range(start, today)], 'shift_assigned')
    return {'ok': True}


# ---------------------------------------------------------------- shift CRUD

SHIFT_VALUES = ('id', 'code', 'name_en', 'name_ne', 'start', 'end', 'grace_in_min', 'grace_out_min', 'early_in_window_min',
                'late_out_window_min', 'break_minutes', 'half_day_threshold_min', 'absent_threshold_min', 'pairing_mode',
                'rounding_min', 'rounding_direction', 'crosses_midnight', 'assigned_employees')

_COLUMN_OF = [('code', 'code'), ('nameEn', 'name_en'), ('nameNe', 'name_ne'), ('start', 'start_time'), ('end', 'end_time'),
              ('graceInMin', 'grace_in_min'), ('graceOutMin', 'grace_out_min'), ('earlyInWindowMin', 'early_in_window_min'),
              ('lateOutWindowMin', 'late_out_window_min'), ('breakMinutes', 'break_minutes'),
              ('halfDayThresholdMin', 'half_day_threshold_min'), ('absentThresholdMin', 'absent_threshold_min'),
              ('pairingMode', 'pairing_mode'), ('roundingMin', 'rounding_min'), ('roundingDirection', 'rounding_direction')]


def _shift_rows(company_id: str | None):
    """The company's shifts in the TS row shape: start/end as 'HH:MM:SS' text, whether the shift runs past midnight
    and how many people are on it today."""
    return (Shift.objects.for_company(company_id)
            .annotate(start=Cast('start_time', TextField()), end=Cast('end_time', TextField()),
                      crosses_midnight=ExpressionWrapper(Q(end_time__lte=F('start_time')), output_field=BooleanField()),
                      assigned_employees=Count('shift_assignments', filter=Q(shift_assignments__valid__contains=npt_today())))
            .values(*SHIFT_VALUES))


def _shift_row(r: dict) -> dict:
    r['id'] = str(r['id'])
    return r


def list_shifts(company_id: str | None) -> list[dict]:
    return [_shift_row(r) for r in _shift_rows(company_id).order_by('code')]


def shifts(user: AuthUser) -> list[dict]:
    """GET /shifts: every signed-in user of the company (home page, correction forms)."""
    return list_shifts(user.company_id)


def get_shift(user: AuthUser, shift_id: str) -> dict:
    sid = parse_uuid(shift_id)
    r = _shift_rows(user.company_id).filter(pk=sid).first()
    if not r:
        raise NotFoundError('shift not found')
    return _shift_row(r)


def create_shift(user: AuthUser, body: dict) -> dict:
    _require_module(user, 'attendance')
    b = plain(validate(ShiftIn, body))
    with transaction.atomic():
        s = Shift.objects.create(company_id=user.company_id, name_ne=b.get('nameNe'),
                                 **{col: b[k] for k, col in _COLUMN_OF if k != 'nameNe'})
        audit('create', 'shift', actor_id=user.id, row_id=s.id, after=b)
    return {'id': str(s.id)}


def update_shift(user: AuthUser, shift_id: str, body: dict) -> dict:
    """Rule changes apply going forward: unlocked days of this month are recomputed for the people on the shift."""
    _require_module(user, 'attendance')
    sid = parse_uuid(shift_id)
    b = plain(validate(ShiftIn, body, partial=True))
    with transaction.atomic():
        before = _shift_rows(user.company_id).filter(pk=sid).first()
        if not before:
            raise NotFoundError('shift not found')
        changes = _changes(b, _COLUMN_OF)
        if changes:
            Shift.objects.filter(pk=sid).update(**changes)
        emps = list(ShiftAssignment.objects.for_company(user.company_id).filter(shift_id=sid, valid__contains=npt_today()).values_list('employee_id', flat=True))
        today = _today()
        month_start = f'{today[:8]}01'
        enqueue_recompute([(e, d) for e in emps for d in date_range(month_start, today)], 'shift_rules_changed')
        audit('update', 'shift', actor_id=user.id, row_id=sid, before=_shift_row(before), after=b)
    return {'ok': True, 'recomputeQueued': len(emps)}


def grace_for_all(user: AuthUser, body: dict) -> dict:
    """One grace for the whole company: every shift gets the same minutes for coming late and leaving early. People
    with their own rules (employee_attendance_rule) keep them."""
    _require_module(user, 'attendance')
    sets = {}
    for key, col in (('graceInMin', 'grace_in_min'), ('graceOutMin', 'grace_out_min')):
        v = (body or {}).get(key)
        if v is None:
            continue
        if not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 240:
            raise BadRequestError('grace is a whole number of minutes from 0 to 240')
        sets[col] = v
    if not sets:
        raise BadRequestError('give the grace minutes')
    with transaction.atomic():
        n = Shift.objects.for_company(user.company_id).update(**sets)
        emps = list(ShiftAssignment.objects.for_company(user.company_id).filter(valid__contains=npt_today())
                    .values_list('employee_id', flat=True))
        today = _today()
        enqueue_recompute([(e, d) for e in emps for d in date_range(f'{today[:8]}01', today)], 'shift_rules_changed')
        audit('update', 'shift', actor_id=user.id, after={'allShifts': True, **sets})
    return {'ok': True, 'shifts': n}


def delete_shift(user: AuthUser, shift_id: str) -> dict:
    """Refuse to delete a shift that employees still use; the UI reassigns first (destructive-action rule)."""
    _require_module(user, 'attendance')
    sid = parse_uuid(shift_id)
    mine = Shift.objects.for_company(user.company_id).filter(pk=sid)
    with transaction.atomic():
        if not mine.exists():
            raise NotFoundError('shift not found')
        from hajiri.db.models import ShiftPatternDay
        patterns = (ShiftPatternDay.objects.for_company(user.company_id).filter(shift_id=sid)
                    .values('pattern_id').distinct().count())
        if patterns:
            raise ConflictError(f'shift is used by {patterns} rotation pattern(s); change them first')
        assignments = ShiftAssignment.objects.for_company(user.company_id).filter(shift_id=sid, valid__upper_inf=True).count()
        future = Roster.objects.for_company(user.company_id).filter(shift_id=sid, local_date__gte=npt_today()).count()
        if assignments > 0 or future > 0:
            raise ConflictError(f'shift is assigned to {assignments} employee(s) and {future} future roster day(s); reassign first')
        used = (Exists(ShiftAssignment.objects.filter(shift=OuterRef('pk'))) | Exists(Roster.objects.filter(shift=OuterRef('pk')))
                | Exists(AttendanceDay.objects.filter(shift=OuterRef('pk'))))
        deleted, _ = mine.exclude(used).delete()
        if not deleted:
            if not mine.exists():
                raise NotFoundError('shift not found')
            raise ConflictError('shift has historical assignments or attendance; it cannot be deleted')
        audit('delete', 'shift', actor_id=user.id, row_id=sid)
    return {'ok': True}


# ---------------------------------------------------------------- shift swaps shown on the roster page (read only)

SWAP_VALUES = dict(
    requester_name=F('requester__name_en'), requester_code=F('requester__emp_code'), colleague_name=F('colleague__name_en'),
    colleague_code=F('colleague__emp_code'), requester_shift_code=F('requester_shift__code'),
    requester_shift_name=F('requester_shift__name_en'), colleague_shift_code=F('colleague_shift__code'),
    colleague_shift_name=F('colleague_shift__name_en'))


def team_swaps(user: AuthUser, from_: str | None, to: str | None) -> list[dict]:
    """The field module's GET /field/swaps?scope=team, for the roster page: HR company-wide, managers their people."""
    if not has_role(user, *MODULE_ROLES['attendance'], 'manager'):
        raise ForbiddenError('only managers and HR see team swaps')
    qs = ShiftSwap.objects.for_company(_company_of(user))
    if from_:
        qs = qs.filter(local_date__gte=from_)
    if to:
        qs = qs.filter(local_date__lte=to)
    if not has_module(user, 'attendance'):
        qs = qs.filter(manages(user.employee_id, F('requester_id'), F('local_date'))
                       | manages(user.employee_id, F('colleague_id'), F('local_date')))
    return list(qs.order_by('-local_date', '-created_at').values(
        'id', 'local_date', 'status', 'reason', 'colleague_note', 'created_at', 'decided_at', 'requester_id', 'colleague_id',
        **SWAP_VALUES)[:500])
