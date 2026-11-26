"""
A company's holidays (B10): adding, changing and cancelling them, the official
list (import, differences, corrections), and the one place that turns a holiday change into recomputed attendance.

- A holiday belongs to the company's calendar for the BS year of its date (holiday_calendars.py). Adding one by hand
  to a year without a calendar makes that calendar, published, so the holiday applies at once as it always did.
  Importing the official list into a year without a calendar makes a draft: its holidays apply to nobody until HR
  publishes it.
- Every change is audited with the holiday's full row before and after (applicability included) and goes through
  `holiday_changed`, which recomputes the affected days for everyone employed on them, people who left since
  included (their final settlement reads those days). A day payroll has locked is never rewritten
  (attendance/service.py).
- Cancelling keeps the row (status, who, when, why); adding the same holiday again restores it, with its elections.
- The official list is `holiday_catalog.py` (every date with its source). Importing never changes a holiday that
  already exists: a company that imported an earlier, wrong list sees the differences and applies the ones it wants.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime
from uuid import UUID

from django.db import transaction
from django.db.backends.postgresql.psycopg_any import DateRange
from django.db.models import F, Q
from django.utils import timezone

from hajiri.attendance.service import enqueue_recompute
from hajiri.core.audit import audit
from hajiri.core.auth import MODULE_ROLES, AuthUser, has_role
from hajiri.core.errors import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from hajiri.core.validation import parse_uuid, plain, validate
from hajiri.db.models import (
    Branch, BsCalendar, Company, Employee, EmployeeAssignment, Holiday, HolidayApplicability, HolidayCalendar, WorkerCategory,
)

from .filters import HolidayFilter
from .holiday_catalog import CatalogEntry, awaiting_notice, catalog_for, catalog_years, dated
from .holiday_rules import DIMENSIONS, in_force
from .serializers import ApplyDefaultsIn, HolidayCancelIn, HolidayIn, HolidayQueryIn, ImportDefaultIn

CANCELLED = Holiday.Status.CANCELLED
PUBLISHED = HolidayCalendar.Status.PUBLISHED
DRAFT = HolidayCalendar.Status.DRAFT
# A holiday from one of these sources must say which notice or Rajpatra entry it follows.
OFFICIAL_SOURCES = {Holiday.Source.RAJPATRA, Holiday.Source.MOHA_NOTICE, Holiday.Source.CABINET, Holiday.Source.PROVINCE,
                    Holiday.Source.LOCAL_LEVEL}
# Values a dimension accepts, where there is a fixed set (places are free text, compared ignoring case and spacing).
DIMENSION_VALUES = {'gender': Employee.Gender.values, 'disability': ['true'],
                    'employment_type': EmployeeAssignment.EmploymentType.values,
                    'engagement_type': EmployeeAssignment.EngagementType.values}
LOCATION_DIMENSIONS = ('province', 'district', 'municipality')

# One holiday in GET /shifts/holidays: the TS keys, then provenance, status and scope.
ROW_VALUES = ('id', 'branch_id', 'local_date', 'bs_date', 'name_en', 'name_ne', 'gender_scope', 'optional', 'kind', 'source',
              'source_ref', 'source_url', 'source_date', 'date_rule', 'status', 'counts_toward_sec41', 'observances',
              'catalog_key', 'note', 'cancel_reason', 'cancelled_at')
_SNAPSHOT = tuple(v for v in ROW_VALUES if v != 'id') + ('calendar_id',)
# Body keys and their columns; the NULLABLE ones are cleared by an explicit null in a PATCH, the others keep the column.
_COLUMNS = [('localDate', 'local_date'), ('nameEn', 'name_en'), ('nameNe', 'name_ne'), ('branchId', 'branch_id'),
            ('genderScope', 'gender_scope'), ('optional', 'optional'), ('kind', 'kind'), ('source', 'source'),
            ('sourceRef', 'source_ref'), ('sourceUrl', 'source_url'), ('sourceDate', 'source_date'), ('dateRule', 'date_rule'),
            ('status', 'status'), ('countsTowardSec41', 'counts_toward_sec41'), ('observances', 'observances'), ('note', 'note')]
_NULLABLE = ('branchId', 'sourceRef', 'sourceUrl', 'sourceDate', 'note')
_BLANK_IS_NULL = ('sourceRef', 'sourceUrl', 'note')


# ---------------------------------------------------------------- helpers

def _require_attendance(user: AuthUser) -> None:
    if not has_role(user, *MODULE_ROLES['attendance']):
        raise ForbiddenError(f"requires role {' or '.join(MODULE_ROLES['attendance'])}")


def _iso(v) -> str:
    return v.isoformat() if isinstance(v, date) else str(v)[:10]


def _lock_company(company_id: str) -> None:
    """Serialise changes to one company's holidays and calendars (a NULL branch_id never conflicts in the UNIQUE
    constraint) without blocking inserts that reference the company row."""
    Company.objects.select_for_update(no_key=True).filter(pk=company_id).first()


def _assert_branch(company_id: str, branch_id: str | None) -> None:
    if branch_id and not Branch.objects.for_company(company_id).filter(pk=branch_id).exists():
        raise NotFoundError('branch not found')


def _bs_of(ad) -> str | None:
    return BsCalendar.objects.filter(ad_date=ad).values_list('bs_date', flat=True).first()


def bs_year_of(ad) -> int | None:
    return BsCalendar.objects.filter(ad_date=ad).values_list('bs_year', flat=True).first()


def _json(v):
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return str(v) if isinstance(v, UUID) else v


def scopes_of(company_id: str, holiday_ids) -> dict[str, list[dict]]:
    """{holiday_id: [{dimension, value}]}, sorted, as stored."""
    out: dict[str, list[dict]] = defaultdict(list)
    for hid, dim, value in (HolidayApplicability.objects.for_company(company_id).filter(holiday_id__in=list(holiday_ids))
                            .order_by('dimension', 'value').values_list('holiday_id', 'dimension', 'value')):
        out[str(hid)].append({'dimension': dim, 'value': value})
    return out


def rows(company_id: str, qs) -> list[dict]:
    """Holiday rows for the API: ROW_VALUES, the calendar's status (null: no calendar, applies as published) and the
    applicability rows."""
    found = list(qs.annotate(calendar_status=F('calendar__status')).order_by('local_date', 'id')
                 .values(*ROW_VALUES, 'calendar_status'))
    scope = scopes_of(company_id, [r['id'] for r in found])
    return [{**r, 'applicability': scope.get(str(r['id']), [])} for r in found]


def _snapshot(company_id: str, holiday_id) -> dict:
    """The full row, as audited before and after a change."""
    r = Holiday.objects.for_company(company_id).filter(pk=holiday_id).values(*_SNAPSHOT).get()
    return {k: _json(v) for k, v in r.items()} | {'applicability': scopes_of(company_id, [holiday_id]).get(str(holiday_id), [])}


def _clean_applicability(items, company_id: str) -> list[tuple[str, str]]:
    """Validated (dimension, value) pairs, without duplicates. Religion is never a dimension. A worker category is
    named by its id, which must be one of the company's (hajiri/workforce: categories can be renamed, the id stays)."""
    out = set()
    for it in items or []:
        dim, value = it['dimension'], ' '.join(str(it['value']).split())
        if dim not in DIMENSIONS:
            raise BadRequestError(f"unknown applicability dimension: {dim} (known: {', '.join(sorted(DIMENSIONS))})")
        allowed = DIMENSION_VALUES.get(dim)
        if allowed is not None and value not in allowed:
            raise BadRequestError(f"applicability {dim} must be one of: {', '.join(allowed)}")
        if not value:
            raise BadRequestError(f'applicability {dim} needs a value')
        if dim == 'worker_category':
            value = value.lower()
        out.add((dim, value))
    categories = {v for d, v in out if d == 'worker_category'}
    if categories:
        ids = {v for v in categories if _is_uuid(v)}
        known = {str(i) for i in WorkerCategory.objects.for_company(company_id).filter(pk__in=ids).values_list('id', flat=True)}
        unknown = sorted(categories - known)
        if unknown:
            raise BadRequestError(f"applicability worker_category: not a worker category of this company: {', '.join(unknown)}")
    return sorted(out)


def _is_uuid(v: str) -> bool:
    try:
        UUID(v)
    except ValueError:
        return False
    return True


def _set_applicability(company_id: str, holiday_id, pairs: list[tuple[str, str]]) -> None:
    HolidayApplicability.objects.for_company(company_id).filter(holiday_id=holiday_id).delete()
    HolidayApplicability.objects.bulk_create([HolidayApplicability(holiday_id=holiday_id, dimension=d, value=v)
                                              for d, v in pairs])


def _columns(b: dict, *, partial: bool) -> dict:
    """The holiday columns a validated body sets. In a PATCH, a key sent as null keeps its column unless it is one of
    the nullable keys (null clears it)."""
    out = {}
    for k, col in _COLUMNS:
        if k not in b:
            continue
        v = b[k]
        if k in _BLANK_IS_NULL and isinstance(v, str) and not v.strip():
            v = None
        if v is None and partial and k not in _NULLABLE:
            continue
        out[col] = v
    return out


def _check(row: dict) -> None:
    if row.get('date_rule') == Holiday.DateRule.TENTATIVE and row.get('status') == Holiday.Status.CONFIRMED:
        raise BadRequestError('an expected date (dateRule tentative) cannot be confirmed: set dateRule to fixed when the '
                              'notice gives the date')
    if row.get('source') in OFFICIAL_SOURCES and not row.get('source_ref'):
        raise BadRequestError('sourceRef is required for a holiday from an official source (the notice or Rajpatra '
                              'reference it follows)')


def _live(company_id: str, calendar_id) -> bool:
    """Whether holidays of this calendar apply (no calendar: yes)."""
    return calendar_id is None or HolidayCalendar.objects.for_company(company_id).filter(pk=calendar_id, status=PUBLISHED).exists()


def employees_on(company_id: str, days) -> list[str]:
    """Everyone employed on at least one of the days, whatever their status today: a holiday change must also reach
    people who left after that day (their final settlement still reads it)."""
    days = sorted({d if isinstance(d, date) else date.fromisoformat(str(d)[:10]) for d in days})
    if not days:
        return []
    lo, hi = days[0], days[-1]
    qs = (Employee.objects.for_company(company_id)
          .filter(Q(join_date__isnull=True) | Q(join_date__lte=hi))
          .filter(Q(exit_date__isnull=True) | Q(exit_date__gte=lo)))
    return [str(i) for i in qs.values_list('id', flat=True)]


def holiday_changed(company_id: str, days, reason: str) -> int:
    """Every holiday change ends here: the days are recomputed for everyone employed on them. Returns the number of
    (employee, day) pairs queued. Locked days are left as they are by the recompute itself."""
    days = sorted({_iso(d) for d in days if d})
    if not days:
        return 0
    ids = employees_on(company_id, days)
    enqueue_recompute([(e, d) for e in ids for d in days], reason)
    return len(ids) * len(days)


def ensure_calendar(company_id: str, bs_year: int, actor_id: str | None, status: str) -> HolidayCalendar:
    """The company's calendar for the year, made with `status` when there is none (call with the company locked)."""
    cal = HolidayCalendar.objects.for_company(company_id).filter(bs_year=bs_year).first()
    if cal:
        return cal
    now = timezone.now() if status == PUBLISHED else None
    cal = HolidayCalendar.objects.create(company_id=company_id, bs_year=bs_year, status=status, published_at=now,
                                         published_by_id=actor_id if now else None, created_by_id=actor_id)
    audit('create', 'holiday_calendar', actor_id=actor_id, row_id=cal.pk, after={'bsYear': bs_year, 'status': status})
    return cal


def calendar_for(company_id: str, ad, actor_id: str | None) -> HolidayCalendar | None:
    """The calendar a holiday on `ad` belongs to (made, published, when its year has none); None outside the BS table."""
    year = bs_year_of(ad)
    return ensure_calendar(company_id, year, actor_id, PUBLISHED) if year is not None else None


# ---------------------------------------------------------------- reading

def list_holidays(user: AuthUser, query: dict | None = None) -> list[dict]:
    """GET /shifts/holidays?from=&to=&branchId=&includeCancelled=: the company's holidays. Cancelled ones only when
    asked; holidays of a draft calendar only for HR and attendance admins (they apply to nobody yet)."""
    q = plain(validate(HolidayQueryIn, query or {}))
    qs = Holiday.objects.for_company(user.company_id)
    if not q.get('includeCancelled'):
        qs = qs.exclude(status=CANCELLED)
    if not has_role(user, *MODULE_ROLES['attendance']):
        qs = in_force(qs)
    f = HolidayFilter({'date_from': q.get('from'), 'date_to': q.get('to'), 'branch': q.get('branchId')}, queryset=qs)
    return rows(user.company_id, f.qs)


def get_holiday(user: AuthUser, holiday_id: str) -> dict:
    found = rows(user.company_id, Holiday.objects.for_company(user.company_id).filter(pk=parse_uuid(holiday_id)))
    if not found:
        raise NotFoundError('holiday not found')
    return found[0]


# ---------------------------------------------------------------- adding, changing, cancelling

def create_holiday(user: AuthUser, body: dict) -> dict:
    """POST /shifts/holidays: add a holiday (to its year's calendar). Adding a cancelled holiday again (same date, name
    and branch) restores it."""
    _require_attendance(user)
    b = plain(validate(HolidayIn, body))
    cid = user.company_id
    pairs = _clean_applicability(b.get('applicability'), cid)
    cols = _columns(b, partial=False)
    _check(cols)
    with transaction.atomic():
        _assert_branch(cid, b.get('branchId'))
        _lock_company(cid)
        # The UNIQUE constraint treats NULL branch_id as distinct, so company-wide duplicates are refused explicitly.
        same = (Holiday.objects.for_company(cid).filter(branch_id=b.get('branchId'), local_date=b['localDate'], name_en=b['nameEn'])
                .values('id', 'status').first())
        if same and same['status'] != CANCELLED:
            raise ConflictError('this holiday already exists for that date')
        cal = calendar_for(cid, b['localDate'], user.id)
        fields = cols | {'bs_date': _bs_of(b['localDate']), 'calendar_id': cal.pk if cal else None}
        if same:
            hid, before = same['id'], _snapshot(cid, same['id'])
            Holiday.objects.for_company(cid).filter(pk=hid).update(**fields, cancel_reason=None, cancelled_at=None,
                                                                   cancelled_by_id=None, updated_at=timezone.now(),
                                                                   updated_by_id=user.id)
            _set_applicability(cid, hid, pairs)
            audit('restore', 'holiday', actor_id=user.id, row_id=hid, before=before, after=_snapshot(cid, hid))
        else:
            hid = Holiday.objects.create(company_id=cid, created_by_id=user.id, **fields).pk
            _set_applicability(cid, hid, pairs)
            audit('create', 'holiday', actor_id=user.id, row_id=hid, after=_snapshot(cid, hid))
        queued = holiday_changed(cid, [b['localDate']], 'holiday_added') if _live(cid, fields['calendar_id']) else 0
    return {'id': str(hid), 'recomputeQueued': queued} | ({'restored': True} if same else {})


def update_holiday(user: AuthUser, holiday_id: str, body: dict) -> dict:
    """PATCH /shifts/holidays/<id>: change a holiday; the days before and after the change are recomputed."""
    _require_attendance(user)
    hid = parse_uuid(holiday_id)
    b = plain(validate(HolidayIn, body, partial=True))
    cid = user.company_id
    pairs = _clean_applicability(b['applicability'], cid) if 'applicability' in b else None
    with transaction.atomic():
        _assert_branch(cid, b.get('branchId'))
        _lock_company(cid)
        # A cancelled holiday is not found here, as a deleted one was (add it again to restore it).
        row = (Holiday.objects.for_company(cid).select_for_update().filter(pk=hid).exclude(status=CANCELLED)
               .values('local_date', 'name_en', 'branch_id', 'status', 'date_rule', 'source', 'source_ref', 'calendar_id').first())
        if not row:
            raise NotFoundError('holiday not found')
        changes = _columns(b, partial=True)
        merged = row | changes
        _check(merged)
        if {'local_date', 'name_en', 'branch_id'} & set(changes) and (
                Holiday.objects.for_company(cid).filter(branch_id=merged['branch_id'], local_date=merged['local_date'],
                                                        name_en=merged['name_en']).exclude(pk=hid).exists()):
            raise ConflictError('this holiday already exists for that date')
        if not changes and pairs is None:
            return {'ok': True}
        before = _snapshot(cid, hid)
        if 'local_date' in changes:
            cal = calendar_for(cid, changes['local_date'], user.id)
            changes |= {'bs_date': _bs_of(changes['local_date']), 'calendar_id': cal.pk if cal else None}
        Holiday.objects.for_company(cid).filter(pk=hid).update(**changes, updated_at=timezone.now(), updated_by_id=user.id)
        if pairs is not None:
            _set_applicability(cid, hid, pairs)
        after = _snapshot(cid, hid)
        audit('update', 'holiday', actor_id=user.id, row_id=hid, before=before, after=after)
        if _live(cid, row['calendar_id']) or _live(cid, after['calendar_id']):
            holiday_changed(cid, [row['local_date'], after['local_date']], 'holiday_changed')
    return {'ok': True}


def cancel_holiday(user: AuthUser, holiday_id: str, body: dict | None = None) -> dict:
    """DELETE /shifts/holidays/<id> {reason?}: cancel the holiday. The row stays (status cancelled, who, when, why)
    and the day is recomputed; add it again to restore it."""
    _require_attendance(user)
    hid = parse_uuid(holiday_id)
    b = plain(validate(HolidayCancelIn, body or {}))
    reason = (b.get('reason') or '').strip() or None
    cid = user.company_id
    with transaction.atomic():
        _lock_company(cid)
        row = (Holiday.objects.for_company(cid).select_for_update().filter(pk=hid).exclude(status=CANCELLED)
               .values('local_date', 'calendar_id').first())
        if not row:
            raise NotFoundError('holiday not found')
        before = _snapshot(cid, hid)
        now = timezone.now()
        Holiday.objects.for_company(cid).filter(pk=hid).update(status=CANCELLED, cancelled_at=now, cancelled_by_id=user.id,
                                                               cancel_reason=reason, updated_at=now, updated_by_id=user.id)
        audit('cancel', 'holiday', actor_id=user.id, row_id=hid, before=before,
              after={'status': CANCELLED, 'cancel_reason': reason})
        if _live(cid, row['calendar_id']):
            holiday_changed(cid, [row['local_date']], 'holiday_removed')
    return {'ok': True}


def branch_location_changed(company_id: str, branch_id: str) -> int:
    """A branch's province, district or municipality changed: recompute the days of holidays limited by place for
    the employees at that branch on those days."""
    limited = HolidayApplicability.objects.for_company(company_id).filter(dimension__in=LOCATION_DIMENSIONS)
    days = sorted({_iso(d) for d in in_force(Holiday.objects.for_company(company_id).filter(pk__in=limited.values('holiday_id')))
                   .values_list('local_date', flat=True)})
    if not days:
        return 0
    span = DateRange(date.fromisoformat(days[0]), date.fromisoformat(days[-1]), '[]')
    ids = {str(e) for e in EmployeeAssignment.objects.for_company(company_id).filter(branch_id=branch_id, valid__overlap=span)
           .values_list('employee_id', flat=True)}
    enqueue_recompute([(e, d) for e in ids for d in days], 'branch_location_changed')
    return len(ids) * len(days)


# ---------------------------------------------------------------- the official list

def _no_list(bs_year: int) -> BadRequestError:
    years = ', '.join(str(y) for y in catalog_years())
    return BadRequestError(f'default list available for BS {years} only; add others via POST /shifts/holidays')


def _entry_values(e: CatalogEntry) -> dict:
    """Who an entry's holiday is for, in the holiday's own columns."""
    return {'gender_scope': e.gender, 'optional': e.optional}


def _entry_scope(e: CatalogEntry) -> list[dict]:
    """An entry's applicability rows: the districts it is limited to, employees with disabilities."""
    pairs = [('district', d) for d in e.districts] + ([('disability', 'true')] if e.disability_only else [])
    return [{'dimension': d, 'value': v} for d, v in sorted(pairs)]


def _entry_source(e: CatalogEntry) -> dict:
    return {'kind': e.kind, 'source': e.source(), 'source_ref': e.source_ref(), 'source_url': e.source_url(),
            'source_date': e.source_date_ad(), 'catalog_key': e.key, 'observances': list(e.observances),
            'note': e.note or None, 'status': Holiday.Status.CONFIRMED, 'date_rule': Holiday.DateRule.FIXED}


def _company_rows(company_id: str, entries: list[CatalogEntry], *, cancelled: bool) -> dict[tuple[str, str], dict]:
    days = [date.fromisoformat(e.ad) for e in entries]
    qs = Holiday.objects.for_company(company_id).filter(branch__isnull=True, local_date__in=days)
    if not cancelled:
        qs = qs.exclude(status=CANCELLED)
    found = qs.values('id', 'local_date', 'name_en', 'gender_scope', 'optional', 'calendar_id')
    return {(r['local_date'].isoformat(), r['name_en']): r for r in found}


def _corrections(company_id: str, entries: list[CatalogEntry]) -> list[dict]:
    """Company-wide holidays that match an entry (same date and name) but differ from it in who they are for."""
    have = _company_rows(company_id, entries, cancelled=False)
    scope = scopes_of(company_id, [r['id'] for r in have.values()])
    out = []
    for e in entries:
        row = have.get((e.ad, e.name_en))
        if not row:
            continue
        changes = [{'field': f, 'from': row[f], 'to': v} for f, v in _entry_values(e).items() if row[f] != v]
        now, want = scope.get(str(row['id']), []), _entry_scope(e)
        if now != want:
            changes.append({'field': 'applicability', 'from': now, 'to': want})
        if changes:
            out.append({'key': e.key, 'holidayId': str(row['id']), 'localDate': e.ad, 'nameEn': e.name_en,
                        'changes': changes, 'sourceRef': e.source_ref(), 'officialScope': e.official_scope,
                        'note': e.note, 'calendarId': row['calendar_id']})
    return out


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return v


def defaults(user: AuthUser, query: dict) -> dict:
    """GET /shifts/holidays/defaults?bsYear=: what the official list for the year would add, what waits for a MoHA
    notice, and how the company's existing holidays differ from the corrected list."""
    _require_attendance(user)
    b = validate(ImportDefaultIn, {'bsYear': _int(query.get('bsYear'))})
    entries = catalog_for(b['bsYear'])
    base = {'bsYear': b['bsYear'], 'years': catalog_years(), 'available': entries is not None}
    if entries is None:
        return {**base, 'total': 0, 'missing': 0, 'awaitingNotice': [], 'corrections': []}
    listed = dated(entries)
    have = _company_rows(user.company_id, listed, cancelled=True)      # a cancelled holiday was HR's choice
    return {**base, 'total': len(listed), 'missing': sum(1 for e in listed if (e.ad, e.name_en) not in have),
            'awaitingNotice': [{'key': e.key, 'nameEn': e.name_en, 'officialScope': e.official_scope,
                                'sourceRef': e.source_ref(), 'note': e.note} for e in awaiting_notice(entries)],
            'corrections': [{k: v for k, v in c.items() if k != 'calendarId'}
                            for c in _corrections(user.company_id, listed)]}


def import_defaults(user: AuthUser, body: dict) -> dict:
    """POST /shifts/holidays/import-default {bsYear, projectedOverride?}: add the year's official holidays the company
    does not have yet, each with its source and scope. Into a year without a calendar they go as a draft (published with
    POST /shifts/holiday-calendars/<bsYear>/publish); into a published calendar they apply at once. Holidays that
    already exist, cancelled ones included, are left as they are (see `defaults` for the differences).

    A holiday whose AD date is not fixed by official months yet (a day of a projected BS month, bs_months.unfixed_days)
    is held back and listed in `heldProjected`, unless projectedOverride {reason} is given; that override is audited."""
    from hajiri.core.bs_months import require_projected_override, unfixed_days
    _require_attendance(user)
    b = validate(ImportDefaultIn, body)
    entries = catalog_for(b['bsYear'])
    if entries is None:
        raise _no_list(b['bsYear'])
    listed = dated(entries)
    cid = user.company_id
    with transaction.atomic():
        _lock_company(cid)
        cal = ensure_calendar(cid, b['bsYear'], user.id, DRAFT)
        have = _company_rows(cid, listed, cancelled=True)
        todo = [e for e in listed if (e.ad, e.name_en) not in have]
        unfixed = {d['ad']: d for d in unfixed_days(sorted({e.ad for e in todo}))}
        held = [e for e in todo if e.ad in unfixed]
        if held and b.get('projectedOverride'):
            for y, m in sorted({(unfixed[e.ad]['bsYear'], unfixed[e.ad]['bsMonth']) for e in held}):
                require_projected_override(actor_id=user.id, company_id=cid, bs_year=y, bs_month=m,
                                           override=b['projectedOverride'], action='holiday_import',
                                           context={'holidayYear': b['bsYear'], 'holidays': [e.key for e in held]})
            held = []
        todo = [e for e in todo if e not in held]
        bs = dict(BsCalendar.objects.filter(ad_date__in=[date.fromisoformat(e.ad) for e in todo]).values_list('ad_date', 'bs_date'))
        new = Holiday.objects.bulk_create([
            Holiday(company_id=cid, calendar=cal, branch=None, local_date=date.fromisoformat(e.ad),
                    bs_date=bs.get(date.fromisoformat(e.ad)), name_en=e.name_en, created_by_id=user.id,
                    **_entry_values(e), **_entry_source(e))
            for e in todo])
        HolidayApplicability.objects.bulk_create([
            HolidayApplicability(holiday_id=h.pk, dimension=s['dimension'], value=s['value'])
            for h, e in zip(new, todo) for s in _entry_scope(e)])
        audit('import', 'holiday', actor_id=user.id, after={'bsYear': b['bsYear'], 'inserted': len(new),
                                                            'calendarStatus': cal.status,
                                                            **({'heldProjected': [e.key for e in held]} if held else {})})
        if cal.status == PUBLISHED:
            holiday_changed(cid, [e.ad for e in todo], 'holiday_import')
    # The days awaiting a notice are in GET /holidays/defaults.
    out = {'inserted': len(new), 'total': len(listed), 'calendarStatus': cal.status}
    if held:
        out['heldProjected'] = [{'key': e.key, 'nameEn': e.name_en, 'localDate': e.ad, 'bsDate': unfixed[e.ad]['label']}
                                for e in held]
    return out


def apply_defaults(user: AuthUser, body: dict) -> dict:
    """POST /shifts/holidays/defaults/apply {bsYear, keys}: bring the chosen existing holidays in line with the
    corrected official list (for example a national holiday imported as optional, or a valley holiday that applied to
    everyone), and record the official source on them. Each change is audited with its before and after values; the
    days are recomputed where the holiday's calendar is published and attendance is not locked."""
    _require_attendance(user)
    b = validate(ApplyDefaultsIn, body)
    entries = catalog_for(b['bsYear'])
    if entries is None:
        raise _no_list(b['bsYear'])
    by_key = {e.key: e for e in entries}
    cid = user.company_id
    wanted = set(b['keys'])
    with transaction.atomic():
        _lock_company(cid)
        found = {c['key']: c for c in _corrections(cid, dated(entries))}
        unknown = sorted(wanted - set(found))
        if unknown:
            raise BadRequestError(f"nothing to correct for: {', '.join(unknown)}")
        days = []
        for key in sorted(wanted):
            c = found[key]
            after = {ch['field']: ch['to'] for ch in c['changes']}
            columns = {k: v for k, v in after.items() if k != 'applicability'}
            Holiday.objects.for_company(cid).filter(pk=c['holidayId']).update(**columns, **_entry_source(by_key[key]),
                                                                              updated_at=timezone.now(), updated_by_id=user.id)
            if 'applicability' in after:
                _set_applicability(cid, c['holidayId'], [(s['dimension'], s['value']) for s in after['applicability']])
            audit('update', 'holiday', actor_id=user.id, row_id=c['holidayId'],
                  before={ch['field']: ch['from'] for ch in c['changes']} | {'local_date': c['localDate'], 'name_en': c['nameEn']},
                  after=after | {'reason': 'official list correction', 'sourceRef': c['sourceRef']})
            if _live(cid, c['calendarId']):
                days.append(c['localDate'])
        queued = holiday_changed(cid, days, 'holiday_changed')
    return {'applied': len(wanted), 'recomputeQueued': queued}
