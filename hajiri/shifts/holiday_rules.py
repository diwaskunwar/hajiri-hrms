"""
Which holidays apply to an employee on a day: the one rule that the attendance engine's inputs, leave day counting,
the late clock-in block, the calendars, reminders and the Sec 41 check share (-2).

A holiday is in force when it is not cancelled and its calendar is published (a holiday without a calendar counts as
published). A provisional holiday is in force: it is flagged, not ignored. It applies to an employee on its date when:

- it is company-wide, or for the branch the employee is assigned to that day;
- it is for everyone, or for the employee's gender (`gender_scope`);
- every applicability dimension it has matches the employee that day (any of the values of a dimension): gender,
  disability, the branch's province, district or municipality, the employment type; another module can register more
  (`register_dimension`, for example a worker category);
- it is not optional, or the employee has an active election for it (by holiday, or by one of its observance codes).

An optional holiday is never dropped for everyone and never given to everyone: it is a holiday for exactly the
employees who elected it. A district holiday applies to nobody at a branch whose district is not recorded.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Callable

from django.db.backends.postgresql.psycopg_any import DateRange
from django.db.models import Q

from hajiri.db.models import Branch, Employee, EmployeeAssignment, Holiday, HolidayApplicability, HolidayElection

HOLIDAY_FIELDS = ('id', 'local_date', 'branch_id', 'gender_scope', 'optional', 'name_en', 'name_ne', 'observances',
                  'status', 'kind', 'counts_toward_sec41', 'calendar_id')


@dataclass(frozen=True)
class Dimension:
    """One way a holiday can be limited to some employees. `value_of(person, day)` gives the employee's value(s) that
    day (`day`: their branch and employment type on the date); `normalise` makes stored and employee values comparable."""
    key: str
    label: str
    value_of: Callable[[dict, dict], set[str]]
    normalise: Callable[[str], str]


def _place(value: str) -> str:
    return ' '.join(str(value).split()).casefold()


def _branch_field(field: str) -> Callable[[dict, dict], set[str]]:
    def get(person: dict, day: dict) -> set[str]:
        v = (day.get('branch') or {}).get(field)
        return {_place(v)} if v else set()
    return get


DIMENSIONS: dict[str, Dimension] = {}


def register_dimension(key: str, label: str, value_of: Callable[[dict, dict], set[str]],
                       normalise: Callable[[str], str] = str.strip) -> None:
    """Add a dimension (another module's employee attribute, such as a worker category). Religion must never be one."""
    DIMENSIONS[key] = Dimension(key, label, value_of, normalise)


register_dimension('gender', 'Gender', lambda p, d: {p['gender']} if p.get('gender') else set())
register_dimension('disability', 'Persons with disabilities', lambda p, d: {'true' if p.get('disability') else 'false'},
                   lambda v: v.strip().lower())
register_dimension('province', 'Province (branch)', _branch_field('province'), _place)
register_dimension('district', 'District (branch)', _branch_field('district'), _place)
register_dimension('municipality', 'Municipality (branch)', _branch_field('municipality'), _place)
register_dimension('employment_type', 'Employment type',
                   lambda p, d: {d['employment_type']} if d.get('employment_type') else set())
# The industrial workforce's worker category (by id) and engagement type (direct or contract labour), from the dated
# assignment (hajiri/workforce/placement.py).
register_dimension('worker_category', 'Worker category',
                   lambda p, d: {str(d['worker_category_id'])} if d.get('worker_category_id') else set(),
                   lambda v: v.strip().lower())
register_dimension('engagement_type', 'Engagement type',
                   lambda p, d: {d['engagement_type']} if d.get('engagement_type') else set())

# Dimensions read from the employee's assignment on the day (branch, employment type, worker category, engagement).
_PER_DAY = {'province', 'district', 'municipality', 'employment_type', 'worker_category', 'engagement_type'}


def _day(v) -> date:
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def in_force(qs):
    """Holidays that count: not cancelled, and in a published calendar (or in none)."""
    return qs.exclude(status=Holiday.Status.CANCELLED).filter(Q(calendar__isnull=True) | Q(calendar__status='published'))


def candidate_holidays(company_id: str, lo, hi):
    """The holidays in force in [lo, hi]."""
    return in_force(Holiday.objects.for_company(company_id).filter(local_date__range=(_day(lo), _day(hi))))


def _in_range(rng, d: date) -> bool:
    if rng is None or rng.isempty:
        return False
    if rng.lower is not None and (d < rng.lower if rng.lower_inc else d <= rng.lower):
        return False
    if rng.upper is not None and (d > rng.upper if rng.upper_inc else d >= rng.upper):
        return False
    return True


def applicability_of(company_id: str, holiday_ids) -> dict[str, dict[str, set[str]]]:
    """{holiday_id: {dimension: {normalised values}}}."""
    out: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for hid, dim, value in (HolidayApplicability.objects.for_company(company_id).filter(holiday_id__in=list(holiday_ids))
                            .values_list('holiday_id', 'dimension', 'value')):
        d = DIMENSIONS.get(dim)
        out[str(hid)][dim].add(d.normalise(value) if d else value)
    return out


def active_elections(company_id: str, employee_ids) -> dict[str, tuple[set[str], set[str]]]:
    """{employee_id: (elected holiday ids, elected observance codes)} for the active elections."""
    out: dict[str, tuple[set[str], set[str]]] = defaultdict(lambda: (set(), set()))
    rows = HolidayElection.objects.for_company(company_id).filter(employee_id__in=list(employee_ids), withdrawn_at__isnull=True)
    for eid, hid, code in rows.values_list('employee_id', 'holiday_id', 'observance'):
        ids, codes = out[str(eid)]
        if hid:
            ids.add(str(hid))
        if code:
            codes.add(code)
    return out


def elected(holiday: dict, elections: tuple[set[str], set[str]] | None) -> bool:
    if not elections:
        return False
    ids, codes = elections
    return str(holiday['id']) in ids or bool(codes.intersection(holiday.get('observances') or ()))


def matches_scope(holiday: dict, person: dict, day: dict, scope: dict[str, set[str]] | None) -> bool:
    """Branch, gender_scope and applicability, leaving `optional` aside."""
    if holiday['branch_id'] is not None and str(holiday['branch_id']) != str(day.get('branch_id') or ''):
        return False
    if holiday['gender_scope'] != Holiday.GenderScope.ALL and holiday['gender_scope'] != person.get('gender'):
        return False
    for dim, values in (scope or {}).items():
        d = DIMENSIONS.get(dim)
        if d is None or not (d.value_of(person, day) & values):
            return False                                   # an unknown dimension never widens a holiday
    return True


def applies(holiday: dict, person: dict, day: dict, scope=None, elections=None) -> bool:
    """Whether one holiday applies to one person on its date."""
    if not matches_scope(holiday, person, day, scope):
        return False
    return not holiday['optional'] or elected(holiday, elections)


def _with_disability(company_id: str, people: list[dict]) -> list[dict]:
    missing = [p['id'] for p in people if 'disability' not in p]
    if not missing:
        return people
    flags = {str(i): bool(v) for i, v in Employee.objects.for_company(company_id).filter(pk__in=missing)
             .values_list('id', 'disability')}
    return [p if 'disability' in p else {**p, 'disability': flags.get(str(p['id']), False)} for p in people]


def _distance(rng, d: date) -> int:
    """Days from the date to the range: 0 inside it, a large number for an empty range."""
    if rng is None or rng.isempty:
        return 1 << 30
    if _in_range(rng, d):
        return 0
    if rng.lower is not None and d <= rng.lower:
        return (rng.lower - d).days + (0 if rng.lower_inc else 1)
    return (d - rng.upper).days + (0 if rng.upper_inc else 1)


def day_context(company_id: str, employee_ids, lo, hi, *, nearest: bool = False) -> Callable[[str, date], dict]:
    """A function (employee_id, date) -> {branch_id, employment_type, worker_category_id, engagement_type, branch:
    {province, district, municipality}}.
    With `nearest`, a day no assignment covers (before joining, after leaving) takes the closest assignment in
    [lo, hi]: what the calendar would give the person there (the Sec 41 check of a whole year)."""
    span = DateRange(_day(lo), _day(hi), '[]')
    rows = list(EmployeeAssignment.objects.for_company(company_id)
                .filter(employee_id__in=[str(e) for e in employee_ids], valid__overlap=span)
                .values_list('employee_id', 'branch_id', 'employment_type', 'worker_category_id', 'engagement_type', 'valid'))
    by_emp: dict[str, list] = defaultdict(list)
    for eid, branch, etype, category, engagement, valid in rows:
        by_emp[str(eid)].append(((branch, etype, category, engagement), valid))
    branches = {str(b['id']): b for b in Branch.objects.for_company(company_id).filter(pk__in={r[1] for r in rows if r[1]})
                .values('id', 'province', 'district', 'municipality')}

    def get(employee_id: str, d: date) -> dict:
        mine = by_emp.get(str(employee_id), ())
        hit = next((a for a, v in mine if _in_range(v, d)), None)
        if hit is None and nearest and mine:
            hit = min(mine, key=lambda r: _distance(r[1], d))[0]
        branch, etype, category, engagement = hit or (None, None, None, None)
        return {'branch_id': branch, 'employment_type': etype, 'worker_category_id': category, 'engagement_type': engagement,
                'branch': branches.get(str(branch)) if branch else None}
    return get


def holiday_map(company_id: str, people: list[dict] | None, lo, hi, *, employee_ids=None,
                include_unelected: bool = False, holidays=None, nearest: bool = False) -> dict[tuple[str, str], list[dict]]:
    """
    {(employee_id, 'YYYY-MM-DD'): [holiday rows]} for every holiday that applies to each person in [lo, hi], in a fixed
    number of queries. `people` are dicts with 'id' and 'gender' (disability is loaded when missing), or pass
    `employee_ids`. With `include_unelected`, optional holidays the person could elect but has not are included too,
    with `applies` False (for calendars that show them); every row carries `applies` and `elected`. `holidays`
    replaces the holidays in force (to work out what a change would do). `nearest`: see day_context.
    """
    hols = holidays if holidays is not None else list(
        candidate_holidays(company_id, lo, hi).order_by('local_date', 'id').values(*HOLIDAY_FIELDS))
    if not hols:
        return {}
    if people is None:
        people = list(Employee.objects.for_company(company_id).filter(pk__in=list(employee_ids or []))
                      .values('id', 'gender', 'disability'))
    people = _with_disability(company_id, people)
    if not people:
        return {}
    ids = [str(p['id']) for p in people]
    scopes = applicability_of(company_id, [h['id'] for h in hols])
    need_days = any(h['branch_id'] for h in hols) or any(_PER_DAY & set(s) for s in scopes.values())
    context = day_context(company_id, ids, lo, hi, nearest=nearest) if need_days else (lambda _e, _d: {'branch_id': None})
    elections = active_elections(company_id, ids) if any(h['optional'] for h in hols) else {}
    out: dict[tuple[str, str], list[dict]] = {}
    for p in people:
        eid = str(p['id'])
        mine = elections.get(eid)
        for h in hols:
            d = _day(h['local_date'])
            day = context(eid, d)
            scope = scopes.get(str(h['id']))
            ok = applies(h, p, day, scope, mine)
            if not ok and not (include_unelected and h['optional'] and matches_scope(h, p, day, scope)):
                continue
            row = {**h, 'local_date': d.isoformat(), 'applies': ok, 'elected': bool(h['optional'] and elected(h, mine))}
            out.setdefault((eid, d.isoformat()), []).append(row)
    return out


def holiday_dates(company_id: str, person: dict, lo, hi) -> set[str]:
    """The dates in [lo, hi] that are a holiday for one person."""
    found = holiday_map(company_id, [person], lo, hi)
    return {d for (_e, d), rows in found.items() if any(r['applies'] for r in rows)}


def is_holiday_for(company_id: str, employee_id: str | None, local_date, *, gender: str | None,
                   branch_id: str | None) -> bool:
    """Whether the day is a holiday for the employee, whose gender and branch that day the caller already has."""
    d = _day(local_date)
    hols = list(candidate_holidays(company_id, d, d).values(*HOLIDAY_FIELDS))
    if not hols:
        return False
    scopes = applicability_of(company_id, [h['id'] for h in hols])
    if not employee_id:
        # No employee: only holidays for everyone they cover, without elections or applicability.
        return any(not h['optional'] and not scopes.get(str(h['id']))
                   and matches_scope(h, {'gender': gender}, {'branch_id': branch_id}, None) for h in hols)
    person = _with_disability(company_id, [{'id': employee_id, 'gender': gender}])[0]
    day = {'branch_id': branch_id, 'employment_type': None, 'worker_category_id': None, 'engagement_type': None, 'branch': None}
    if any(_PER_DAY & set(s) for s in scopes.values()):
        day = {**day_context(company_id, [employee_id], d, d)(employee_id, d), 'branch_id': branch_id,
               'branch': Branch.objects.for_company(company_id).filter(pk=branch_id)
               .values('province', 'district', 'municipality').first()
               if branch_id else None}
    mine = active_elections(company_id, [employee_id]).get(str(employee_id)) if any(h['optional'] for h in hols) else None
    return any(applies(h, person, day, scopes.get(str(h['id'])), mine) for h in hols)
