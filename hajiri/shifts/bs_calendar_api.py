"""
The BS calendar's month lengths and their provenance, and its corrections, for the API (shifts/api.py BsCalendarView
and friends; hajiri/core/bs_months.py and bs_corrections.py hold the logic).
"""
from __future__ import annotations

from engines.bs_calendar import BsRangeError
from hajiri.core import bs_corrections, bs_months
from hajiri.core.auth import AuthUser
from hajiri.core.errors import NotFoundError
from hajiri.core.validation import plain, validate

from .serializers import BsMonthsQueryIn, CorrectionIn, CorrectionPreviewIn


def calendar(user: AuthUser) -> dict:
    """GET /shifts/bs-calendar: the month lengths in force and each month's status, for every signed-in user (the
    frontend's date conversions follow it), plus whether this user may propose corrections."""
    from hajiri.core.companies import is_platform_admin
    return {**bs_months.table(), 'canCorrect': is_platform_admin(user)}


def months(user: AuthUser, query: dict) -> dict:
    """GET /shifts/bs-calendar/months?year=: a year's months with their provenance (source, note, verification)."""
    q = validate(BsMonthsQueryIn, query)
    try:
        return {'year': q['year'], 'months': bs_months.year_months(q['year'])}
    except BsRangeError as e:
        raise NotFoundError(str(e)) from None


def preview(user: AuthUser, body: dict) -> dict:
    return bs_corrections.preview(user, plain(validate(CorrectionPreviewIn, body)))


def propose(user: AuthUser, body: dict) -> dict:
    return bs_corrections.propose(user, plain(validate(CorrectionIn, body)))


def corrections(user: AuthUser) -> dict:
    return bs_corrections.corrections(user)


def correction(user: AuthUser, correction_id: str) -> dict:
    return bs_corrections.get(user, correction_id)


def cancel(user: AuthUser, correction_id: str) -> dict:
    return bs_corrections.cancel(user, correction_id)

