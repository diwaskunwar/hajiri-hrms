"""The nightly retention run (retention.py): dry runs until HR signs off a category, then deletions with an
audit entry each; a failed company is rolled back and HR and administrators are e-mailed."""
from hajiri.worker.registry import daily_job

from .retention import run_all


@daily_job('retention')
def retention(now):
    return run_all(now)
