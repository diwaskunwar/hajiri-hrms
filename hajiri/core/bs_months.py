"""
BS month lengths with their provenance: the bs_calendar_month table says, for every
month of the calendar table, how many days it has, where it starts, and whether that is official (checked against a
Government of Nepal source), secondary (historical, from published tables) or projected (no official source yet).

- month_status(): the one question payroll and holiday imports ask: "is this BS month official or projected, and on
  what source?".
- require_projected_override(): payroll periods and runs in a projected month need an explicit reason, audited.
- unfixed_days(): the days a holiday import holds back without such a reason (their AD date is not fixed yet).
- The table is append-only: a correction (hajiri/core/bs_corrections.py) adds rows, the newest row of a month is the
  one in force.
- The conversion engine (engines.bs_calendar) ships the same lengths in code. When an approved correction changes a
  length, every process switches to the table's lengths: sync_engine() runs when a request starts and before each
  background job (at most every SYNC_SECONDS), and right away in the process that applied the correction.

The provenance shipped with this release (SHIPPED_* below) is what migration 0034 wrote; a test
keeps the two equal. A database whose table is empty (a test database after a flush) answers from it too.
"""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta, timezone

from django.db import transaction

from engines.bs_calendar import (
    ANCHOR_AD, ANCHOR_BS, BS_MONTH_DAYS, BS_MONTH_NAMES_EN, BsRangeError, ad_to_bs, shipped_month_days, use_month_days,
)
from hajiri.core.audit import audit
from hajiri.core.clock import NPT
from hajiri.core.errors import BadRequestError, ConflictError
from hajiri.db.models import BsCalendarMonth

log = logging.getLogger(__name__)

Status = BsCalendarMonth.Status
FIELDS = ('id', 'bs_year', 'bs_month', 'days', 'start_ad', 'status', 'source_ref', 'source_url', 'note', 'verified_at',
          'verified_by_id', 'correction_id')
SYNC_SECONDS = 5.0
_sync = {'version': None, 'checked': 0.0}
# The shortest a BS month can be: the first 29 days of a month whose start is fixed are fixed too.
MIN_MONTH_DAYS = 29

# ---------------------------------------------------------------- provenance shipped with this release

MOHA = 'MoHA annual holiday notice, Nepal Rajpatra Part 5'
GAZETTES = {
    2080: ('Vol 72 No 65 (2079-12-02)', 'https://www.moha.gov.np/page/public-holidays-for-2080'),
    2081: ('Vol 73 No 54 (2080-10-29)', 'https://www.moha.gov.np/page/government-and-public-holidays-in-2081'),
    2082: ('Vol 74 No 59 (2081-11-15)', 'https://www.moha.gov.np/page/government-and-public-holidays-in-2082'),
    2083: ('Vol 75 No 67 (2082-11-18)', 'https://www.moha.gov.np/page/government-and-public-holidays-in-2083'),
}
# The audit that checked the official months against the gazettes.
VERIFIED_AT = datetime(2026, 11, 15, tzinfo=timezone(timedelta(hours=5, minutes=45)))
CSV = ('nepali-datetime calendar_bs.csv',
       'https://raw.githubusercontent.com/arneec/nepali-datetime/master/nepali_datetime/data/calendar_bs.csv')


def shipped_provenance(y: int, m: int) -> dict:
    """status, source_ref, source_url, note and verified_at of one month as this release ships them."""
    if y in GAZETTES and not (y == 2083 and m == 12):
        gazette, url = GAZETTES[y]
        ref = f'{MOHA}, {gazette}, Saturday list'
        if m == 12:     # a Chaitra's length also needs the first Saturdays of the next year's list
            ref = f'{MOHA}, {gazette} and {GAZETTES[y + 1][0]}, Saturday lists'
        return {'status': Status.OFFICIAL, 'source_ref': ref, 'source_url': url, 'verified_at': VERIFIED_AT,
                'note': 'Length implied by the Saturday list of the notice.'}
    if y == 2083:
        return {'status': Status.PROJECTED, 'source_ref': f'Projection: {CSV[0]}', 'source_url': CSV[1], 'verified_at': None,
                'note': ('Length unverified: it needs the 2084 notice or the approved patro, and '
                         'neither was published on 2026-11-16. Its start (2027-03-15) follows from the official months '
                         'before it.')}
    if y >= 2084:
        note = ('No official source: no approved 2084 patro and no MoHA 2084 list (checked again '
                'on 2026-11-16). Other converters disagree on some 2084 months.' if y == 2084 else
                'No official source.')
        if y in (2086, 2089, 2090):
            note += ' The 2086, 2089 and 2090 rows are identical, which suggests placeholder values.'
        return {'status': Status.PROJECTED, 'source_ref': f'Projection: {CSV[0]}', 'source_url': CSV[1], 'verified_at': None,
                'note': note}
    note = 'Cross-checked against three converters in October 2026; not checked against an official source.'
    if y == 2062:
        note += ' Sources differ on the Baishakh/Jestha split (31/31 here, 30/32 in py-nepali).'
    return {'status': Status.SECONDARY, 'source_ref': CSV[0], 'source_url': CSV[1], 'verified_at': None, 'note': note}


def month_starts(table: dict[int, tuple[int, ...]]) -> dict[tuple[int, int], date]:
    """{(year, month): first AD day} of a month-length table, counted from the anchor (ANCHOR_BS = ANCHOR_AD)."""
    years = sorted(table)
    start = ANCHOR_AD - timedelta(days=sum(sum(table[y]) for y in years if y < ANCHOR_BS[0]))
    out = {}
    for y in years:
        for m, days in enumerate(table[y], start=1):
            out[(y, m)] = start
            start += timedelta(days=days)
    return out


def shipped_rows() -> list[dict]:
    """Every month as this release ships it: bs_year, bs_month, days, start_ad and its provenance."""
    table = shipped_month_days()
    starts = month_starts(table)
    return [{'bs_year': y, 'bs_month': m, 'days': d, 'start_ad': starts[(y, m)], **shipped_provenance(y, m)}
            for y in sorted(table) for m, d in enumerate(table[y], start=1)]


def ensure_rows() -> int:
    """Write the shipped rows into an empty table (a test database after a flush; migration 0034 fills it on every
    install), so that a correction always adds to a complete table. Returns the rows written."""
    if BsCalendarMonth.objects.exists():
        return 0
    return len(BsCalendarMonth.objects.bulk_create([BsCalendarMonth(**r) for r in shipped_rows()]))


# ---------------------------------------------------------------- reading the table

def _latest():
    """The row in force of every month (the newest)."""
    return BsCalendarMonth.objects.order_by('bs_year', 'bs_month', '-id').distinct('bs_year', 'bs_month')


def _view(r: dict) -> dict:
    start = r['start_ad']
    y, m = r['bs_year'], r['bs_month']
    return {'bsYear': y, 'bsMonth': m, 'label': f'{BS_MONTH_NAMES_EN[m - 1]} {y}', 'days': r['days'],
            'startAd': start.isoformat(), 'endAd': (start + timedelta(days=r['days'] - 1)).isoformat(),
            'status': str(r['status']), 'projected': r['status'] == Status.PROJECTED, 'sourceRef': r['source_ref'],
            'sourceUrl': r['source_url'], 'note': r['note'],
            'verifiedAt': r['verified_at'].astimezone(NPT).isoformat() if r.get('verified_at') else None,
            'verifiedBy': r.get('verified_by_id') and str(r['verified_by_id']),
            'correctionId': r.get('correction_id') and str(r['correction_id']), 'version': r.get('id')}


def _shipped_view(y: int, m: int) -> dict:
    """A month answered from the shipped provenance and the engine (the table has no row for it)."""
    if y not in BS_MONTH_DAYS or not 1 <= m <= 12:
        raise BsRangeError(f'BS {y}-{m:02d} is outside the BS calendar table')
    starts = month_starts(dict(BS_MONTH_DAYS))
    return _view({'bs_year': y, 'bs_month': m, 'days': BS_MONTH_DAYS[y][m - 1], 'start_ad': starts[(y, m)],
                  **shipped_provenance(y, m)})


def month_status(bs_year: int, bs_month: int) -> dict:
    """{bsYear, bsMonth, label, days, startAd, endAd, status, projected, sourceRef, sourceUrl, note, verifiedAt, ...}
    of one month. Raises BsRangeError for a month outside the table."""
    r = BsCalendarMonth.objects.filter(bs_year=bs_year, bs_month=bs_month).order_by('-id').values(*FIELDS).first()
    return _view(r) if r else _shipped_view(bs_year, bs_month)


def statuses(pairs) -> dict[tuple[int, int], dict]:
    """month_status of many (bs_year, bs_month) pairs in one query; months outside the table are left out."""
    wanted = {(int(y), int(m)) for y, m in pairs}
    if not wanted:
        return {}
    rows = _latest().filter(bs_year__in=sorted({y for y, _m in wanted})).values(*FIELDS)
    out = {(r['bs_year'], r['bs_month']): _view(r) for r in rows if (r['bs_year'], r['bs_month']) in wanted}
    for y, m in wanted - set(out):
        try:
            out[(y, m)] = _shipped_view(y, m)
        except BsRangeError:
            pass
    return out


def year_months(bs_year: int) -> list[dict]:
    """The twelve months of a year with their provenance (GET /shifts/bs-calendar/months)."""
    found = statuses((bs_year, m) for m in range(1, 13))
    if len(found) != 12:
        raise BsRangeError(f'BS {bs_year} is outside the BS calendar table')
    return [found[(bs_year, m)] for m in range(1, 13)]


def _all_status() -> dict[tuple[int, int], str]:
    found = {(y, m): str(s) for y, m, s in _latest().values_list('bs_year', 'bs_month', 'status')}
    if not found:
        return {(r['bs_year'], r['bs_month']): str(r['status']) for r in shipped_rows()}
    return found


def table() -> dict:
    """The whole table in force for the frontend's calendar (GET /shifts/bs-calendar): {version, months: {year: [12
    lengths]}, status: {year: [12 statuses]}}. version is null while the table is empty (the shipped calendar)."""
    months: dict[str, list[int]] = {}
    status: dict[str, list[str]] = {}
    version = None
    for r in _latest().values('id', 'bs_year', 'bs_month', 'days', 'status'):
        y = str(r['bs_year'])
        months.setdefault(y, [0] * 12)[r['bs_month'] - 1] = r['days']
        status.setdefault(y, [''] * 12)[r['bs_month'] - 1] = str(r['status'])
        version = max(version or 0, r['id'])
    if not months:
        for r in shipped_rows():
            y = str(r['bs_year'])
            months.setdefault(y, [0] * 12)[r['bs_month'] - 1] = r['days']
            status.setdefault(y, [''] * 12)[r['bs_month'] - 1] = str(r['status'])
    return {'version': version, 'months': months, 'status': status}


def lengths() -> dict[int, tuple[int, ...]]:
    """{year: 12 lengths} in force, from the table ({} while it is empty)."""
    out: dict[int, list[int]] = {}
    for y, m, d in _latest().values_list('bs_year', 'bs_month', 'days'):
        out.setdefault(y, [0] * 12)[m - 1] = d
    return {y: tuple(v) for y, v in out.items()}


def version() -> int | None:
    """The newest row id: changes whenever a correction adds rows."""
    return BsCalendarMonth.objects.order_by('-id').values_list('id', flat=True).first()


# ---------------------------------------------------------------- the engine follows the table

def sync_engine(*, force: bool = False) -> bool:
    """Make the engine use the table's lengths if a correction changed them (checked at most every SYNC_SECONDS unless
    forced). Returns True when the engine's table changed."""
    now = time.monotonic()
    if not force and now - _sync['checked'] < SYNC_SECONDS:
        return False
    _sync['checked'] = now
    v = version()
    if v is None or (v == _sync['version'] and not force):
        return False
    current = lengths()
    _sync['version'] = v
    if sorted(current) != sorted(BS_MONTH_DAYS) or current == dict(BS_MONTH_DAYS):
        return False
    use_month_days(current)
    log.warning('BS calendar: the engine now uses the corrected month lengths of bs_calendar_month (version %s)', v)
    return True


def sync_quietly(**_kwargs) -> None:
    """request_started receiver and background-job hook: a correction applied by another process reaches this one
    within SYNC_SECONDS. Only outside a transaction, so the engine never takes lengths that are not committed (a
    request or job that starts inside one, which only tests do, leaves the check to the next one; it then adds no query
    to what a test counts). Never fails the request or the job; the next one tries again."""
    try:
        if transaction.get_connection().in_atomic_block:
            return
        sync_engine()
    except Exception:
        log.debug('BS calendar sync skipped', exc_info=True)


# ---------------------------------------------------------------- what projected months need

PROJECTED_CODE = 'projected_calendar_month'


def require_projected_override(*, actor_id: str, company_id: str, bs_year: int, bs_month: int, override: dict | None,
                               action: str, context: dict | None = None) -> dict | None:
    """
    A payroll period or run in a projected month (no official source for its length yet) needs `override` =
    {reason}: the dates and the number of days it pays may still change. Without one this raises 409
    projected_calendar_month, naming the month and why it is projected; with one the override is audited
    (bs_calendar_month 'override_projected' on the month's row in force, with the action, the reason and `context`)
    and the month's status is returned.
    Returns None for a month that is not projected (an override sent anyway is ignored).
    """
    try:
        st = month_status(bs_year, bs_month)
    except BsRangeError:
        return None     # the caller reports a month outside the calendar
    if not st['projected']:
        return None
    reason = ((override or {}).get('reason') or '').strip()
    if not reason:
        raise ConflictError(
            f"BS {st['label']} is a projected month: no official source gives its length yet ({st['note']}). Its dates "
            f"({st['startAd']} to {st['endAd']}, {st['days']} days) may change. To go ahead anyway, give a reason "
            '(projectedOverride.reason); it is kept in the audit log.',
            details={'code': PROJECTED_CODE, 'month': st})
    if len(reason) < 5:
        raise BadRequestError('projectedOverride.reason: say why (at least 5 characters)')
    audit('override_projected', 'bs_calendar_month', actor_id=actor_id, row_id=st['version'],
          after={'action': action, 'companyId': str(company_id), 'bsYear': bs_year, 'bsMonth': bs_month, 'reason': reason,
                 'status': st['status'], 'days': st['days'], 'startAd': st['startAd'], 'version': st['version'],
                 **(context or {})})
    return st


def unfixed_days(days) -> list[dict]:
    """
    The AD days (dates or 'YYYY-MM-DD') whose BS date is not fixed by official data: days of a projected month,
    except the first 29 days of a projected month whose start follows from official months alone (a BS month has at
    least 29 days, so those days cannot move). Each as {ad, bsYear, bsMonth, bsDay, label, note}; days outside the
    table are left out.
    """
    status = None
    out = []
    for d in days:
        iso = d if isinstance(d, str) else d.isoformat()
        try:
            b = ad_to_bs(iso)
        except BsRangeError:
            continue
        status = status or _all_status()
        if status.get((b.year, b.month)) != Status.PROJECTED:
            continue
        if b.day <= MIN_MONTH_DAYS and _start_fixed(status, b.year, b.month):
            continue
        out.append({'ad': iso, 'bsYear': b.year, 'bsMonth': b.month, 'bsDay': b.day,
                    'label': f'{BS_MONTH_NAMES_EN[b.month - 1]} {b.day}, {b.year}'})
    return out


def _start_fixed(status: dict[tuple[int, int], str], y: int, m: int) -> bool:
    """The month's first day follows from official months alone: every month from the anchor up to it is official
    (for a month before the anchor, the month itself and every month after it up to the anchor)."""
    anchor = (ANCHOR_BS[0], ANCHOR_BS[1])
    (cy, cm), stop = (anchor, (y, m)) if (y, m) >= anchor else ((y, m), anchor)
    while (cy, cm) < stop:
        if status.get((cy, cm)) != Status.OFFICIAL:
            return False
        cy, cm = (cy + 1, 1) if cm == 12 else (cy, cm + 1)
    return True
