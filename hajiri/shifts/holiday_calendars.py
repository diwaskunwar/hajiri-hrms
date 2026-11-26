"""
A company's holiday calendar for one BS year as a reviewed artefact.

HR builds a year's calendar (importing the official list into a year without a calendar makes a draft, or
POST /shifts/holiday-calendars starts an empty one), reviews it, then publishes it. Holidays of a draft apply to nobody;
publishing makes them apply and recomputes their days (holidays.holiday_changed). A published calendar is not
unpublished: later changes are individual holiday changes, each audited.
"""
from __future__ import annotations

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.utils import timezone

from hajiri.core.audit import audit
from hajiri.core.auth import AuthUser
from hajiri.core.errors import BadRequestError, ConflictError, NotFoundError
from hajiri.core.validation import plain, validate
from hajiri.db.models import BsCalendar, Holiday, HolidayCalendar

from .holiday_catalog import awaiting_notice, catalog_for
from .holidays import CANCELLED, DRAFT, PUBLISHED, _lock_company, _require_attendance, holiday_changed, rows
from .serializers import HolidayCalendarIn, PublishCalendarIn

CALENDAR_VALUES = ('id', 'bs_year', 'status', 'published_at', 'published_by_id', 'note', 'created_at')


def _year(v) -> int:
    try:
        y = int(str(v))
    except ValueError:
        raise NotFoundError('holiday calendar not found') from None
    if not 2000 <= y <= 2200:
        raise NotFoundError('holiday calendar not found')
    return y


def _counted(qs):
    live = ~Q(holidays__status=CANCELLED)
    return qs.annotate(
        holidays_count=Count('holidays', filter=live),
        provisional_count=Count('holidays', filter=Q(holidays__status=Holiday.Status.PROVISIONAL)),
        cancelled_count=Count('holidays', filter=Q(holidays__status=CANCELLED)))


def _calendar_row(r: dict) -> dict:
    return {'id': str(r['id']), 'bsYear': r['bs_year'], 'status': r['status'], 'publishedAt': r['published_at'],
            'publishedBy': str(r['published_by_id']) if r['published_by_id'] else None,
            'publishedByName': r.get('published_by__name'), 'note': r['note'], 'createdAt': r['created_at'],
            'holidays': r['holidays_count'], 'provisional': r['provisional_count'], 'cancelled': r['cancelled_count']}


def _values(qs):
    return _counted(qs).values(*CALENDAR_VALUES, 'published_by__name', 'holidays_count', 'provisional_count', 'cancelled_count')


def list_calendars(user: AuthUser) -> dict:
    """GET /shifts/holiday-calendars: the company's calendars, newest year first, with their holiday counts."""
    _require_attendance(user)
    found = _values(HolidayCalendar.objects.for_company(user.company_id).order_by('-bs_year'))
    return {'calendars': [_calendar_row(r) for r in found]}


def year_bounds(bs_year: int):
    """The first and last AD day of a BS year in the BS table, or (None, None)."""
    days = BsCalendar.objects.filter(bs_year=bs_year).order_by('ad_date').values_list('ad_date', flat=True)
    return (days.first(), days.last()) if days.exists() else (None, None)


def get_calendar(user: AuthUser, bs_year) -> dict:
    """GET /shifts/holiday-calendars/<bsYear>: the calendar with every holiday in it (cancelled ones too, with who
    cancelled them and why), and the official list's days that still wait for a notice."""
    _require_attendance(user)
    year = _year(bs_year)
    r = _values(HolidayCalendar.objects.for_company(user.company_id).filter(bs_year=year)).first()
    if not r:
        raise NotFoundError('holiday calendar not found')
    lo, hi = year_bounds(year)
    holidays = Holiday.objects.for_company(user.company_id).filter(
        Q(calendar_id=r['id']) | Q(calendar__isnull=True, local_date__range=(lo, hi)) if lo else Q(calendar_id=r['id']))
    entries = catalog_for(year) or ()
    return {'calendar': _calendar_row(r), 'from': lo, 'to': hi, 'holidays': rows(user.company_id, holidays),
            'awaitingNotice': [{'key': e.key, 'nameEn': e.name_en, 'officialScope': e.official_scope,
                                'sourceRef': e.source_ref(), 'note': e.note} for e in awaiting_notice(entries)]}


def create_calendar(user: AuthUser, body: dict) -> dict:
    """POST /shifts/holiday-calendars {bsYear, note?}: start a draft calendar for a year that has none."""
    _require_attendance(user)
    b = plain(validate(HolidayCalendarIn, body))
    cid = user.company_id
    lo, _hi = year_bounds(b['bsYear'])
    if lo is None:
        raise BadRequestError(f"BS {b['bsYear']} is outside the BS calendar table")
    try:
        with transaction.atomic():
            cal = HolidayCalendar.objects.create(company_id=cid, bs_year=b['bsYear'], status=DRAFT,
                                                 note=(b.get('note') or '').strip() or None, created_by_id=user.id)
            audit('create', 'holiday_calendar', actor_id=user.id, row_id=cal.pk, after={'bsYear': b['bsYear'], 'status': DRAFT})
    except IntegrityError:
        raise ConflictError(f"BS {b['bsYear']} already has a holiday calendar") from None
    return _calendar_row(_values(HolidayCalendar.objects.for_company(cid).filter(pk=cal.pk)).get())


def publish_calendar(user: AuthUser, bs_year, body: dict | None = None) -> dict:
    """POST /shifts/holiday-calendars/<bsYear>/publish {note?}: the draft's holidays start to apply; their days are
    recomputed for everyone employed on them (locked days stay as they are)."""
    _require_attendance(user)
    year = _year(bs_year)
    b = plain(validate(PublishCalendarIn, body or {}))
    cid = user.company_id
    with transaction.atomic():
        _lock_company(cid)
        cal = HolidayCalendar.objects.for_company(cid).select_for_update().filter(bs_year=year).first()
        if not cal:
            raise NotFoundError('holiday calendar not found')
        if cal.status == PUBLISHED:
            raise ConflictError(f'BS {year} is already published')
        days = list(Holiday.objects.for_company(cid).filter(calendar=cal).exclude(status=CANCELLED)
                    .values_list('local_date', flat=True))
        note = (b.get('note') or '').strip() or cal.note
        HolidayCalendar.objects.for_company(cid).filter(pk=cal.pk).update(status=PUBLISHED, published_at=timezone.now(),
                                                                          published_by_id=user.id, note=note)
        audit('publish', 'holiday_calendar', actor_id=user.id, row_id=cal.pk, before={'status': DRAFT},
              after={'status': PUBLISHED, 'bsYear': year, 'holidays': len(days), 'note': note})
        queued = holiday_changed(cid, days, 'holiday_calendar_published')
    return {'ok': True, 'bsYear': year, 'holidays': len(days), 'recomputeQueued': queued}
