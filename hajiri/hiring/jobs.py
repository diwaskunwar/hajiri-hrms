"""Worker job (module-jobs.ts candidatesPurged): the nightly purge of candidates who were not selected, and (unless
HIRING_PURGE_STALE_APPLICATIONS is off) of those whose applications to still-open jobs sat untouched past retention."""
from django.conf import settings

from hajiri.worker.registry import daily_job

from .services import purge_rejected_candidates, purge_stale_applications


@daily_job('candidatesPurged')
def candidates_purged(now):
    n = purge_rejected_candidates(now)
    if getattr(settings, 'HIRING_PURGE_STALE_APPLICATIONS', True):
        n += purge_stale_applications(now)
    return n
