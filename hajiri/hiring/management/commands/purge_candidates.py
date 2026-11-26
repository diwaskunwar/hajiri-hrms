"""
Run the hiring retention purge now, or preview it:

    manage.py purge_candidates --dry-run     # how many candidates each company would lose, nothing removed
    manage.py purge_candidates               # remove them (what the nightly candidatesPurged job does)

Two kinds are removed after each company's retention period (Hiring settings, 180 days by default): candidates whose
applications were all rejected or withdrawn, and candidates whose applications to still-open jobs sat untouched in the
first stage (HIRING_PURGE_STALE_APPLICATIONS). Run the dry run first and agree the result with HR.
"""
from django.conf import settings
from django.core.management.base import BaseCommand

from hajiri.db.models import Company
from hajiri.hiring.services import purge_preview, purge_rejected_candidates, purge_stale_applications


class Command(BaseCommand):
    help = 'Remove (or with --dry-run, count) candidates past the hiring retention period.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='only report how many would be removed')

    def handle(self, *args, dry_run=False, **options):
        stale_on = getattr(settings, 'HIRING_PURGE_STALE_APPLICATIONS', True)
        codes = {str(k): v for k, v in Company.objects.values_list('id', 'code')}
        for row in purge_preview():
            code = codes.get(row['companyId'], row['companyId'])
            stale = row['stale'] if stale_on else 0
            self.stdout.write(f"{code}: retention {row['retentionDays']} days; {row['closed']} with closed applications, "
                              f"{stale} with stale applications to open jobs{'' if stale_on else ' (stale purge off)'}")
        if dry_run:
            self.stdout.write('Dry run: nothing was removed.')
            return
        n = purge_rejected_candidates() + (purge_stale_applications() if stale_on else 0)
        self.stdout.write(f'Removed {n} candidate(s).')
