"""
Close the leave year for a company, or preview it:

    manage.py leave_year_end --company DEMO               # dry run: what would be carried and what would lapse
    manage.py leave_year_end --company DEMO --apply       # post it (idempotent; nothing twice)
    manage.py leave_year_end --company DEMO --as-of 2026-07-20

Each employee's most recent leave-year end on or before --as-of (default today) is closed, by the company's leave-year
setting (fiscal or anniversary); see hajiri/leave/year_end.py. HR can run the same from the Leave year-end page.
"""
from datetime import date

from django.core.management.base import BaseCommand, CommandError

from hajiri.company_settings.management.commands._common import company_id
from hajiri.core.clock import npt_today
from hajiri.leave.year_end import apply_year_end, preview_year_end


class Command(BaseCommand):
    help = 'Close the leave year (carry forward, lapse, expiry): a dry run unless --apply is given.'

    def add_arguments(self, parser):
        parser.add_argument('--company', required=True, help='company code')
        parser.add_argument('--as-of', help='YYYY-MM-DD (default today, Nepal time)')
        parser.add_argument('--apply', action='store_true', help='post the ledger rows (otherwise only report)')

    def handle(self, *args, company, as_of=None, apply=False, **options):
        try:
            when = date.fromisoformat(as_of) if as_of else npt_today()
        except ValueError:
            raise CommandError('--as-of must be YYYY-MM-DD') from None
        cid = company_id(company)
        result = apply_year_end(cid, when) if apply else preview_year_end(cid, when)
        for r in result['rows']:
            state = ' (already applied)' if r.get('applied') else ''
            self.stdout.write(f"{r['empCode']} {r['code']}: year end {r['yearEnd']}, balance {r['balance']}, "
                              f"carried {r['carried']}, lapsed {r['lapsed']}{state}")
        s = result['summary']
        verb = 'Applied' if apply else 'Dry run'
        self.stdout.write(f"{verb} ({s['mode']} leave year): {s['employees']} employee(s), {s['carriedDays']} day(s) "
                          f"carried, {s['lapsedDays']} day(s) lapsing{'' if apply else '; nothing was posted'}.")
