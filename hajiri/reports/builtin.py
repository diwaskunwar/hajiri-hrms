"""
Ready-made reports that can be sent on a schedule (Reports > Scheduled reports), next to the reports saved in the
builder.

Each one is keyed 'attendance:<name>' or 'people:<name>' and runs the same code as its card on the Reports page.
Dates are filled in on every run from the schedule's rhythm, so the copy is always the latest:

* one day:    a daily schedule sends yesterday; weekly and monthly send yesterday too (the last full day).
* a period:   daily = yesterday, weekly = the 7 days before today, monthly = the last 30 days before today.
* a BS month: the Nepali month that yesterday falls in.
* "as of":    today.

Reports that need one chosen person (punch audit) are not offered here.
"""
from __future__ import annotations

from datetime import date, timedelta

from engines.bs_calendar import ad_to_bs
from hajiri.core.errors import NotFoundError

# key: (label, group, what the dates are)
BUILTIN: dict[str, tuple[str, str, str]] = {
    'attendance:daily': ('Daily attendance', 'Attendance', 'day'),
    'attendance:register': ('Monthly attendance register', 'Attendance', 'bs_month'),
    'attendance:ot': ('Overtime register', 'Attendance', 'range'),
    'attendance:late-early': ('Late arrivals and early exits', 'Attendance', 'range'),
    'attendance:exceptions-summary': ('Exceptions summary', 'Attendance', 'range'),
    'attendance:leave-balances': ('Leave balances and liability', 'Attendance', 'none'),
    'attendance:headcount': ('Headcount by branch', 'Attendance', 'none'),
    'attendance:devices': ('Device health', 'Attendance', 'none'),
    'people:headcount-on-date': ('Headcount on a date', 'People', 'as_of'),
    'people:statistics': ('Workforce statistics', 'People', 'none'),
    'people:joiners-leavers': ('Joiners and leavers', 'People', 'range'),
    'people:birthdays-anniversaries': ('Birthdays and work anniversaries', 'People', 'ahead'),
    'people:nominees': ('Nominees', 'People', 'none'),
    'people:emergency-contacts': ('Emergency contacts', 'People', 'none'),
    'people:addresses': ('Addresses', 'People', 'none'),
    'people:education': ('Education', 'People', 'none'),
    'people:licence-register': ('Licence and document register', 'People', 'none'),
    'people:record-completeness': ('Record completeness', 'People', 'none'),
}

RANGE_DAYS = {'daily': 1, 'weekly': 7, 'monthly': 30}


def label(key: str | None) -> str:
    return BUILTIN[key][0] if key in BUILTIN else 'Report'


def choices() -> list[dict]:
    """For the schedule form: grouped options."""
    return [{'value': k, 'label': v[0], 'group': v[1]} for k, v in BUILTIN.items()]


def query_for(key: str, frequency: str, today: date) -> dict:
    """The report's dates for a run on `today`."""
    if key not in BUILTIN:
        raise NotFoundError('report not found')
    kind = BUILTIN[key][2]
    yesterday = today - timedelta(days=1)
    if kind == 'day':
        return {'date': yesterday.isoformat()}
    if kind == 'range':
        return {'from': (today - timedelta(days=RANGE_DAYS.get(frequency, 1))).isoformat(), 'to': yesterday.isoformat()}
    if kind == 'bs_month':
        bs = ad_to_bs(yesterday)
        return {'bsYear': bs.year, 'bsMonth': bs.month}
    if kind == 'as_of':
        return {'date': today.isoformat()}
    if kind == 'ahead':
        return {'from': today.isoformat(), 'days': {'daily': 1, 'weekly': 7}.get(frequency, 31)}
    return {}


def run_csv(actor, key: str, frequency: str, today: date) -> tuple[bytes, str]:
    """Run a ready-made report as `actor` and return (CSV bytes, file stem). Dates are shown in BS like the download."""
    from .csv import table_csv_rows, to_csv
    from .people import people_report
    from .service import attendance_report
    group, name = key.split(':', 1)
    q = {k: str(v) for k, v in query_for(key, frequency, today).items()}
    table = attendance_report(actor, name, q) if group == 'attendance' else people_report(actor, name, q)
    rows = table_csv_rows(table) if group == 'people' else table.rows
    data = to_csv(table.columns, rows)
    return (data.encode() if isinstance(data, str) else data), table.filename
