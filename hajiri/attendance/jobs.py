"""Attendance background jobs, found by the worker (hajiri/worker/registry.py imports each app's jobs module)."""
from .reminders import clock_reminders  # noqa: F401  (registers the periodic job)
