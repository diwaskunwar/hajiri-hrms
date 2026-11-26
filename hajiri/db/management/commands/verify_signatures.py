"""
Check the signatures on workflow decisions, pay-run approvals and gateway punches. The worker runs it every night for
the last day.

    manage.py verify_signatures                 the last 31 days
    manage.py verify_signatures --days 400      further back
    manage.py verify_signatures --json          counts by status as JSON
    manage.py verify_signatures --public-key    the approval public key (base64 Ed25519), for checking elsewhere

Exit status 1 when something does not verify (and a security alert is raised).
"""
from __future__ import annotations

import json
from datetime import timedelta

from django.core.management.base import BaseCommand

from hajiri.core.clock import now
from hajiri.core.signing import public_key, verify_recent


class Command(BaseCommand):
    help = 'Verify approval and punch signatures.'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=31)
        parser.add_argument('--json', action='store_true')
        parser.add_argument('--public-key', action='store_true')

    def handle(self, *args, **o):
        if o['public_key']:
            self.stdout.write(public_key())
            return
        got = verify_recent(now() - timedelta(days=max(1, o['days'])))
        if o['json']:
            self.stdout.write(json.dumps(got, indent=2))
        else:
            for what in ('workflow', 'payroll', 'punches'):
                counts = ', '.join(f'{k} {v}' for k, v in sorted(got[what].items())) or 'none'
                self.stdout.write(f'{what:9} {counts}')
            self.stdout.write(self.style.SUCCESS('all signatures verify') if not got['problems']
                              else self.style.ERROR(f"{got['problems']} do not verify (security alert raised)"))
        if got['problems']:
            raise SystemExit(1)
