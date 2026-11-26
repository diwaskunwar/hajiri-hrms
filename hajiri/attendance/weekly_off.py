"""The weekly day off: the one place that decides whether a date is an employee's weekly off.

The roster decides first. A roster row for the date without a shift (the roster's "Off" cell) makes the day a weekly
off, and a row with a shift makes it a working day whatever the weekday, so a roster can move the weekly off (work
rostered on the usual day off is an ordinary working day, not all overtime). Without a roster row, the employee's
weekly-off weekdays (`Employee.weekly_off_days`, 0 = Sunday ... 6 = Saturday) decide.

Approved shift-change corrections change the shift a day is measured with, never whether it is a day off. Rotation
patterns (workforce/rotation.py) write their days into the roster (roster.source 'pattern'), an off day as an "Off"
cell, so the roster rule above covers them and every caller (attendance engine inputs, clock-in rules, field visits,
leave day counting, calendars) still asks only this module.
"""
from __future__ import annotations

from datetime import date

from engines.bs_calendar import weekday_of

from hajiri.db.models import Employee, Roster

__all__ = ['NOT_ROSTERED', 'is_weekly_off', 'roster_cell', 'roster_cells', 'weekly_off_days_of', 'weekly_offs']


class _NotRostered:
    """No roster row for the day (unlike a row whose shift is empty, which is an "Off" cell)."""

    def __repr__(self) -> str:
        return 'NOT_ROSTERED'


NOT_ROSTERED = _NotRostered()


def _iso(d) -> str:
    return d if isinstance(d, str) else d.isoformat()


def is_weekly_off(local_date: str | date, weekly_off_days, roster_shift_id=NOT_ROSTERED) -> bool:
    """Whether the day is a weekly off. `roster_shift_id`: the roster row's shift for the day (None for an "Off"
    cell), or NOT_ROSTERED when there is no row."""
    if roster_shift_id is not NOT_ROSTERED:
        return roster_shift_id is None
    return weekday_of(_iso(local_date)) in (weekly_off_days or ())


def roster_cell(employee_id: str, local_date: str | date):
    """The roster row's shift id for one day (None for an "Off" cell), or NOT_ROSTERED."""
    row = Roster.objects.filter(employee_id=employee_id, local_date=_iso(local_date)).values_list('shift_id', flat=True)[:1]
    return (str(row[0]) if row[0] else None) if row else NOT_ROSTERED


def roster_cells(employee_ids, lo: str | date, hi: str | date) -> dict[tuple[str, str], str | None]:
    """{(employee_id, 'YYYY-MM-DD'): shift id or None (an "Off" cell)} for every roster row in [lo, hi], one query."""
    ids = list(dict.fromkeys(str(e) for e in employee_ids))
    if not ids:
        return {}
    rows = Roster.objects.filter(employee_id__in=ids, local_date__range=(_iso(lo), _iso(hi)))
    return {(str(e), _iso(d)): (str(s) if s else None) for e, d, s in rows.values_list('employee_id', 'local_date', 'shift_id')}


def weekly_off_days_of(employee_ids) -> dict[str, list[int]]:
    """{employee_id: weekly-off weekdays} in one query."""
    ids = list(dict.fromkeys(str(e) for e in employee_ids))
    return {str(i): list(w or []) for i, w in Employee.objects.filter(pk__in=ids).values_list('id', 'weekly_off_days')}


def weekly_offs(employee_ids, dates, *, weekly_off_days: dict[str, list[int]] | None = None) -> dict[tuple[str, str], bool]:
    """is_weekly_off for every (employee, date) at once, in two queries: {(employee_id, 'YYYY-MM-DD'): bool}.
    `weekly_off_days` ({employee_id: weekdays}) saves the employee query when the caller already has them."""
    ids = list(dict.fromkeys(str(e) for e in employee_ids))
    days = sorted({_iso(d) for d in dates})
    if not ids or not days:
        return {}
    offs = weekly_off_days if weekly_off_days is not None else weekly_off_days_of(ids)
    cells = roster_cells(ids, days[0], days[-1])
    return {(e, d): is_weekly_off(d, offs.get(e), cells.get((e, d), NOT_ROSTERED)) for e in ids for d in days}
