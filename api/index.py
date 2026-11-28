"""Vercel entry point: the Django app as one Python function (vercel.json sends /api/*, /health and /static/* here).

On Vercel there is no always-on process, so the background worker does not run here (RUN_WORKER=false): scheduled
jobs such as clock-in reminders need a scheduler of their own (Vercel Cron or the worker on another host).
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
os.environ.setdefault('RUN_WORKER', 'false')

from config.wsgi import application  # noqa: E402

app = application
