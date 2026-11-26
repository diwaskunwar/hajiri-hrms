"""
Rotation patterns and crews.

A pattern is a cycle of N days, each a shift or off. A crew follows one pattern: on its anchor date it is on day 0,
so the day of the cycle on date d is (d - anchor) mod N. Crews of a continuous operation share a pattern with anchors
a few days apart, e.g. four crews on an 8-day cycle (2 mornings, 2 afternoons, 2 nights, 2 off) anchored 2 days apart
cover every shift every day.

Nothing is generated on its own (a scheduling generator is Part 2): attendance administrators apply crews' patterns to
a date range. Applying writes roster rows with source 'pattern'; an off day becomes an "Off" roster cell, which the
roster-driven weekly off (attendance/weekly_off.py) treats as the weekly off. The same rules as editing the roster by
hand apply: nobody rosters themselves, days payroll locked are never rewritten, and only people the user may
roster are touched. Re-applying rewrites 'pattern' cells only, so cells set by hand stay unless `overwriteManual`.
Pattern cells of a crew's members on days they are in no crew any more are removed. A dry run returns the same
summary and the cells without writing anything; working-time warnings come with both (workforce/working_time.py).

Public interface:
- list_patterns, create_pattern, update_pattern, delete_pattern
- list_crews, create_crew, update_crew, delete_crew, crew_members, add_members, remove_members
- plan(company_id, crews, start, end) -> {(employee_id, iso): shift_id | None}
- apply_rotation(user, body)
"""
from __future__ import annotations

from datetime import date, timedelta

from django.db import IntegrityError, transaction
from django.db.backends.postgresql.psycopg_any import DateRange
from django.db.models import Count, Exists, F, OuterRef, Q

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser, company_id_of, has_module
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.db.models import Branch, Crew, CrewMember, Employee, OrgUnit, Roster, Shift, ShiftPattern, ShiftPatternDay

from hajiri.attendance.weekly_off import NOT_ROSTERED

from .serializers import ApplyIn, CrewIn, MembersIn, PatternIn
from .working_time import schedule_warnings

MAX_DAYS = 92            # one apply covers at most about a quarter
MAX_CELLS = 60_000
PREVIEW_CELLS = 2_000
WARNINGS_SHOWN = 500


def _attendance_admin(user: AuthUser) -> str:
    if not has_module(user, 'attendance'):
        raise ForbiddenError('requires role hr or attendance_admin')
    return company_id_of(user)


def _sid(v):
    return str(v) if v is not None else None


def _conflict_on(e: IntegrityError, key: str, message: str) -> None:
    if key in str(e):
        raise ConflictError(message) from e
    raise e


# ---------------------------------------------------------------- patterns

def _pattern_out(p: dict, days: list) -> dict:
    return {'id': str(p['id']), 'code': p['code'], 'name': p['name'], 'description': p['description'],
            'cycle_days': p['cycle_days'], 'active': p['active'], 'days': days, 'crews': p.get('crew_count', 0)}


def _days_of(company_id: str, pattern_ids) -> dict[str, list]:
    out: dict[str, list] = {}
    for pid, idx, sid in (ShiftPatternDay.objects.for_company(company_id).filter(pattern_id__in=list(pattern_ids))
                          .order_by('pattern_id', 'day_index')
                          .values_list('pattern_id', 'day_index', 'shift_id')):
        out.setdefault(str(pid), []).append(_sid(sid))
    return out


def list_patterns(user: AuthUser) -> list[dict]:
    company_id = _attendance_admin(user)
    # 'crews' is the reverse relation itself, so the count needs another name.
    rows = list(ShiftPattern.objects.for_company(company_id).annotate(crew_count=Count('crews'))
                .order_by('code').values('id', 'code', 'name', 'description', 'cycle_days', 'active', 'crew_count'))
    days = _days_of(company_id, (r['id'] for r in rows))
    return [_pattern_out(r, days.get(str(r['id']), [])) for r in rows]


def _check_shifts(company_id: str, days: list) -> None:
    ids = {d for d in days if d}
    if ids and Shift.objects.for_company(company_id).filter(pk__in=ids).count() != len(ids):
        raise BadRequestError('a shift of the pattern does not exist in your company')


def _write_days(company_id: str, pattern_id, days: list) -> None:
    ShiftPatternDay.objects.for_company(company_id).filter(pattern_id=pattern_id).delete()
    ShiftPatternDay.objects.bulk_create([ShiftPatternDay(pattern_id=pattern_id, day_index=i, shift_id=s) for i, s in enumerate(days)])


def _one_pattern(company_id: str, pid) -> dict:
    p = ShiftPattern.objects.for_company(company_id).filter(pk=pid).values('id', 'code', 'name', 'description', 'cycle_days', 'active').first()
    return _pattern_out(p, _days_of(company_id, [pid]).get(str(pid), []))


def create_pattern(user: AuthUser, body: dict) -> dict:
    company_id = _attendance_admin(user)
    b = plain(validate(PatternIn, body))
    _check_shifts(company_id, b['days'])
    try:
        with transaction.atomic():
            p = ShiftPattern.objects.create(company_id=company_id, code=b['code'], name=b['name'], description=b.get('description'),
                                            cycle_days=len(b['days']), active=b.get('active', True))
            _write_days(company_id, p.pk, b['days'])
            audit('create', 'shift_pattern', actor_id=user.id, row_id=str(p.pk), after=b)
    except IntegrityError as e:
        _conflict_on(e, 'shift_pattern_company_id_code_key', f"a pattern with the code {b['code']} already exists")
    return _one_pattern(company_id, p.pk)


def update_pattern(user: AuthUser, id_: str, body: dict) -> dict:
    """Changing the days changes what the next apply writes; rows already written stay until it is applied again."""
    company_id = _attendance_admin(user)
    pid = parse_uuid(id_)
    b = plain(validate(PatternIn, body, partial=True))
    qs = ShiftPattern.objects.for_company(company_id).filter(pk=pid)
    if not qs.exists():
        raise NotFoundError('pattern not found')
    before = _one_pattern(company_id, pid)
    if 'days' in b:
        _check_shifts(company_id, b['days'])
    sets = {k: b[k] for k in ('code', 'name', 'description', 'active') if k in b}
    try:
        with transaction.atomic():
            if 'days' in b:
                sets['cycle_days'] = len(b['days'])
                _write_days(company_id, pid, b['days'])
            if sets:
                qs.update(**sets)
            audit('update', 'shift_pattern', actor_id=user.id, row_id=pid, before=before, after=b)
    except IntegrityError as e:
        _conflict_on(e, 'shift_pattern_company_id_code_key', f"a pattern with the code {b.get('code')} already exists")
    return _one_pattern(company_id, pid)


def delete_pattern(user: AuthUser, id_: str) -> None:
    company_id = _attendance_admin(user)
    pid = parse_uuid(id_)
    qs = ShiftPattern.objects.for_company(company_id).filter(pk=pid)
    if not qs.exists():
        raise NotFoundError('pattern not found')
    if Crew.objects.for_company(company_id).filter(pattern_id=pid).exists():
        raise ConflictError('crews follow this pattern; give them another one or make the pattern inactive')
    with transaction.atomic():
        qs.delete()          # its days go with it (ON DELETE CASCADE)
        audit('delete', 'shift_pattern', actor_id=user.id, row_id=pid)


# ---------------------------------------------------------------- crews

CREW_COLS = ('id', 'code', 'name', 'pattern_id', 'anchor_date', 'branch_id', 'org_unit_id', 'active')


def _crew_out(r: dict) -> dict:
    return {k: (_sid(v) if k == 'id' or k.endswith('_id') else v) for k, v in r.items()}


def list_crews(user: AuthUser) -> list[dict]:
    from hajiri.core.clock import npt_today
    company_id = _attendance_admin(user)
    today = npt_today()
    rows = (Crew.objects.for_company(company_id)
            .annotate(members_now=Count('members', filter=Q(members__valid__contains=today)))
            .order_by('code').values(*CREW_COLS, 'members_now', pattern_code=F('pattern__code')))
    return [_crew_out(r) for r in rows]


def _check_crew_refs(company_id: str, b: dict) -> None:
    for key, model, label in (('patternId', ShiftPattern, 'pattern'), ('branchId', Branch, 'branch'), ('orgUnitId', OrgUnit, 'unit')):
        if b.get(key) and not model.objects.for_company(company_id).filter(pk=b[key]).exists():
            raise BadRequestError(f'that {label} does not exist in your company')


_CREW_MAP = {'code': 'code', 'name': 'name', 'patternId': 'pattern_id', 'anchorDate': 'anchor_date', 'branchId': 'branch_id',
             'orgUnitId': 'org_unit_id', 'active': 'active'}


def _one_crew(company_id: str, cid) -> dict:
    return _crew_out(Crew.objects.for_company(company_id).filter(pk=cid).values(*CREW_COLS, pattern_code=F('pattern__code')).get())


def create_crew(user: AuthUser, body: dict) -> dict:
    company_id = _attendance_admin(user)
    b = plain(validate(CrewIn, body))
    _check_crew_refs(company_id, b)
    try:
        with transaction.atomic():
            c = Crew.objects.create(company_id=company_id, **{col: b[k] for k, col in _CREW_MAP.items() if k in b})
            audit('create', 'crew', actor_id=user.id, row_id=str(c.pk), after=b)
    except IntegrityError as e:
        _conflict_on(e, 'crew_company_id_code_key', f"a crew with the code {b['code']} already exists")
    return _one_crew(company_id, c.pk)


def update_crew(user: AuthUser, id_: str, body: dict) -> dict:
    company_id = _attendance_admin(user)
    cid = parse_uuid(id_)
    b = plain(validate(CrewIn, body, partial=True))
    qs = Crew.objects.for_company(company_id).filter(pk=cid)
    if not qs.exists():
        raise NotFoundError('crew not found')
    _check_crew_refs(company_id, b)
    before = _one_crew(company_id, cid)
    try:
        with transaction.atomic():
            sets = {col: b[k] for k, col in _CREW_MAP.items() if k in b}
            if sets:
                qs.update(**sets)
            audit('update', 'crew', actor_id=user.id, row_id=cid, before=before, after=b)
    except IntegrityError as e:
        _conflict_on(e, 'crew_company_id_code_key', f"a crew with the code {b.get('code')} already exists")
    return _one_crew(company_id, cid)


def delete_crew(user: AuthUser, id_: str) -> None:
    company_id = _attendance_admin(user)
    cid = parse_uuid(id_)
    qs = Crew.objects.for_company(company_id).filter(pk=cid)
    if not qs.exists():
        raise NotFoundError('crew not found')
    if CrewMember.objects.for_company(company_id).filter(crew_id=cid).exists():
        raise ConflictError('this crew has (or had) members; make it inactive instead of deleting it')
    with transaction.atomic():
        qs.delete()
        audit('delete', 'crew', actor_id=user.id, row_id=cid)


def _crew_of(company_id: str, id_: str):
    c = Crew.objects.for_company(company_id).filter(pk=parse_uuid(id_)).first()
    if c is None:
        raise NotFoundError('crew not found')
    return c


def crew_members(user: AuthUser, id_: str) -> list[dict]:
    company_id = _attendance_admin(user)
    crew = _crew_of(company_id, id_)
    rows = (CrewMember.objects.for_company(company_id).filter(crew_id=crew.pk).order_by('employee__emp_code', 'valid__startswith')
            .values('employee_id', 'valid', 'employee__emp_code', 'employee__name_en'))
    return [{'employeeId': str(r['employee_id']), 'empCode': r['employee__emp_code'], 'name': r['employee__name_en'],
             'validFrom': r['valid'].lower, 'validTo': r['valid'].upper} for r in rows]


def _close_from(company_id: str, employee_ids, start: date) -> None:
    """End every membership of these people at `start`: later ones go, the one running on `start` stops the day before."""
    _end_memberships(CrewMember.objects.for_company(company_id).filter(employee_id__in=list(employee_ids)), start)


def _end_memberships(mine, start: date) -> None:
    mine.filter(valid__startswith__gte=start).delete()
    for m in mine.filter(valid__contains=start).values('employee_id', 'valid'):
        mine.filter(employee_id=m['employee_id'], valid=m['valid']).update(valid=DateRange(m['valid'].lower, start))


def add_members(user: AuthUser, id_: str, body: dict) -> list[dict]:
    """Put people in the crew from a date (open-ended); a membership of another crew stops the day before."""
    company_id = _attendance_admin(user)
    crew = _crew_of(company_id, id_)
    b = plain(validate(MembersIn, body))
    start = date.fromisoformat(b['from'])
    ids = list(dict.fromkeys(b['employeeIds']))
    if Employee.objects.for_company(company_id).filter(pk__in=ids).count() != len(ids):
        raise NotFoundError('employee not found')
    with transaction.atomic():
        _close_from(company_id, ids, start)
        CrewMember.objects.bulk_create([CrewMember(employee_id=e, crew_id=crew.pk, valid=DateRange(start, None)) for e in ids])
        audit('crew_members_added', 'crew', actor_id=user.id, row_id=str(crew.pk), after={'from': b['from'], 'employeeIds': ids})
    return crew_members(user, id_)


def remove_members(user: AuthUser, id_: str, body: dict) -> list[dict]:
    """Take people out of the crew from a date (their last day in it is the day before)."""
    company_id = _attendance_admin(user)
    crew = _crew_of(company_id, id_)
    b = plain(validate(MembersIn, body))
    start = date.fromisoformat(b['from'])
    ids = list(dict.fromkeys(b['employeeIds']))
    mine = CrewMember.objects.for_company(company_id).filter(crew_id=crew.pk, employee_id__in=ids)
    if {str(e) for e in mine.values_list('employee_id', flat=True)} != set(ids):
        raise NotFoundError('employee not found in this crew')
    with transaction.atomic():
        _end_memberships(mine, start)
        audit('crew_members_removed', 'crew', actor_id=user.id, row_id=str(crew.pk), after={'from': b['from'], 'employeeIds': ids})
    return crew_members(user, id_)


# ---------------------------------------------------------------- applying

def _dates(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def plan(company_id: str, crews: list, start: date, end: date) -> dict[tuple[str, str], str | None]:
    """The roster cells the crews' patterns give their members over [start, end], within each membership and each
    person's employment: {(employee_id, 'YYYY-MM-DD'): shift_id or None for off}."""
    days = _days_of(company_id, {c.pattern_id for c in crews})
    cells: dict[tuple[str, str], str | None] = {}
    members = (CrewMember.objects.for_company(company_id)
               .filter(crew_id__in=[c.pk for c in crews], valid__overlap=DateRange(start, end, '[]'), employee__company_id=company_id)
               .values('employee_id', 'crew_id', 'valid', 'employee__join_date', 'employee__exit_date'))
    by_crew = {c.pk: c for c in crews}
    for m in members:
        crew = by_crew[m['crew_id']]
        cycle = days.get(str(crew.pattern_id)) or []
        if not cycle:
            continue
        lo = max(start, m['valid'].lower or start, m['employee__join_date'] or start)
        hi = min(end, (m['valid'].upper - timedelta(days=1)) if m['valid'].upper else end, m['employee__exit_date'] or end)
        for d in _dates(lo, hi):
            cells[(str(m['employee_id']), d.isoformat())] = cycle[(d - crew.anchor_date).days % len(cycle)]
    return cells


def apply_rotation(user: AuthUser, body: dict) -> dict:
    from hajiri.attendance.service import enqueue_recompute
    from hajiri.shifts.services import _locked_days, _manageable, _upsert_cells
    company_id = _attendance_admin(user)
    b = plain(validate(ApplyIn, body))
    start, end = date.fromisoformat(b['from']), date.fromisoformat(b['to'])
    if end < start:
        raise BadRequestError('to must be on or after from')
    if (end - start).days >= MAX_DAYS:
        raise BadRequestError(f'apply at most {MAX_DAYS} days at a time')
    crews = Crew.objects.for_company(company_id).filter(active=True)
    if b.get('crewIds'):
        crews = crews.filter(pk__in=b['crewIds'])
        if crews.count() != len(set(b['crewIds'])):
            raise NotFoundError('crew not found (or inactive)')
    crews = list(crews)
    generated = plan(company_id, crews, start, end)
    if len(generated) > MAX_CELLS:
        raise BadRequestError(f'that is {len(generated)} roster cells; apply a shorter range or fewer crews')
    member_ids = {e for e, _ in generated}
    # Pattern cells on days their person is in no crew any more (they left, or moved out before the range) are stale
    # and go, whichever crews are applied; days in another crew are that crew's to apply.
    in_no_crew = ~Exists(CrewMember.objects.for_company(company_id)
                         .filter(employee_id=OuterRef('employee_id'), valid__contains=OuterRef('local_date')))
    stale = [(str(e), d.isoformat()) for e, d in
             Roster.objects.for_company(company_id).filter(in_no_crew, local_date__range=(start, end), source=Roster.Source.PATTERN)
             .values_list('employee_id', 'local_date')[:MAX_CELLS]]
    allowed = _manageable(user, member_ids | {e for e, _ in stale})
    existing = {(str(e), d.isoformat()): (_sid(s), src) for e, d, s, src in
                Roster.objects.for_company(company_id).filter(employee_id__in=member_ids, local_date__range=(start, end))
                .values_list('employee_id', 'local_date', 'shift_id', 'source')}
    locked = _locked_days(company_id, list(generated) + stale)
    skipped = {'own': 0, 'notAllowed': 0, 'locked': 0, 'manual': 0}
    write: dict[tuple[str, str], str | None] = {}
    unchanged = 0
    for key, shift_id in generated.items():
        eid = key[0]
        if user.employee_id and eid == str(user.employee_id):
            skipped['own'] += 1
        elif eid not in allowed:
            skipped['notAllowed'] += 1
        elif key in locked:
            skipped['locked'] += 1
        elif key in existing and existing[key] == (shift_id, Roster.Source.PATTERN):
            unchanged += 1
        elif key in existing and existing[key][1] == Roster.Source.MANUAL and not b['overwriteManual']:
            skipped['manual'] += 1
        else:
            write[key] = shift_id
    remove = [k for k in stale if k[0] in allowed and k not in locked]
    # Working-time warnings for the schedule as it will be: what is written, what goes, and what stays.
    wt = schedule_warnings(company_id, member_ids, start, end, overrides={**write, **{k: NOT_ROSTERED for k in remove}},
                           max_warnings=WARNINGS_SHOWN)
    names = {str(i): (c, n) for i, c, n in
             Employee.objects.for_company(company_id).filter(pk__in=member_ids).values_list('id', 'emp_code', 'name_en')}
    shifts = {str(i): c for i, c in Shift.objects.for_company(company_id).values_list('id', 'code')}
    preview = [{'employeeId': e, 'empCode': names.get(e, ('', ''))[0], 'name': names.get(e, ('', ''))[1], 'date': d,
                'shiftId': s, 'shiftCode': shifts.get(s) if s else None}
               for (e, d), s in sorted(write.items(), key=lambda kv: (names.get(kv[0][0], ('', ''))[0], kv[0][1]))[:PREVIEW_CELLS]]
    summary = {'dryRun': b['dryRun'], 'from': b['from'], 'to': b['to'], 'crews': len(crews), 'people': len(member_ids),
               'written': len(write), 'removed': len(remove), 'unchanged': unchanged, 'skipped': skipped,
               'cells': preview, 'warnings': wt['warnings'], 'warningCounts': wt['counts'],
               'warningsTruncated': wt['truncated'], 'workingTime': wt['limits']}
    if b['dryRun'] or not (write or remove):
        return summary
    with transaction.atomic():
        for i in range(0, len(write), 2000):
            _upsert_cells(dict(list(write.items())[i:i + 2000]), source=Roster.Source.PATTERN)
        by_person: dict[str, list[str]] = {}
        for e, d in remove:
            by_person.setdefault(e, []).append(d)
        for e, ds in by_person.items():
            Roster.objects.for_company(company_id).filter(employee_id=e, local_date__in=ds, source=Roster.Source.PATTERN).delete()
        enqueue_recompute(list(write) + remove, 'roster_changed')
        audit('rotation_apply', 'roster', actor_id=user.id,
              after={'from': b['from'], 'to': b['to'], 'crewIds': [str(c.pk) for c in crews], 'written': len(write),
                     'removed': len(remove), 'skipped': skipped, 'overwriteManual': b['overwriteManual'],
                     'warnings': sum(wt['counts'].values())})
    return summary
