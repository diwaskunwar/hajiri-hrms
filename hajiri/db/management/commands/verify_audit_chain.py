"""
Check the audit log's chain. The worker runs the same check every night.

    manage.py verify_audit_chain                      every row: links, unkeyed hashes, MACs, and the last anchor
    manage.py verify_audit_chain --from-id 120000     only the rows after that id
    manage.py verify_audit_chain --json               the report as JSON
    manage.py verify_audit_chain --anchor             also record the head outside the database now
    manage.py verify_audit_chain --accept 123456 --reason "written by the old version during the upgrade"
                                                      accept a reported row once it has been explained; the acceptance
                                                      is itself audited and raises a security alert

Exit status 1 when there are problems.
"""
from __future__ import annotations

import getpass
import json

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from hajiri.core.audit import audit
from hajiri.core.audit_chain import ACCEPT_ACTION, verify_chain, write_anchor
from hajiri.core.clock import now
from hajiri.db.models import AuditLog


class Command(BaseCommand):
    help = 'Verify the audit log chain (links, hashes, MACs, anchor).'

    def add_arguments(self, parser):
        parser.add_argument('--from-id', type=int)
        parser.add_argument('--json', action='store_true')
        parser.add_argument('--anchor', action='store_true')
        parser.add_argument('--accept', type=int, metavar='AUDIT_ID')
        parser.add_argument('--reason', default='')

    def handle(self, *args, **o):
        if o['accept'] is not None:
            return self._accept(o['accept'], o['reason'].strip())
        rep = verify_chain(from_id=o['from_id'])
        anchor = write_anchor(now()) if o['anchor'] else None
        if o['json']:
            self.stdout.write(json.dumps({**rep.as_dict(), 'newAnchor': anchor}, indent=2, default=str))
        else:
            self.stdout.write(f'checked {rep.checked} row(s) up to id {rep.head_id}; cut-over at {rep.cutover_id}; '
                              f'{rep.accepted} accepted, {rep.unverifiable} under a key version no longer configured')
            for p in rep.problems:
                self.stdout.write(f"  row {p['id']}: {p['kind']}: {p['detail']}")
            if rep.problem_count > len(rep.problems):
                self.stdout.write(f'  ... {rep.problem_count - len(rep.problems)} more')
            if anchor:
                self.stdout.write(f"anchored the head (row {anchor['headId']})")
            self.stdout.write(self.style.SUCCESS('chain intact') if rep.ok
                              else self.style.ERROR(f'{rep.problem_count} problem(s)'))
        if not rep.ok:
            raise SystemExit(1)

    def _accept(self, audit_id: int, reason: str) -> None:
        if not reason:
            raise CommandError('--accept needs --reason: what explains the row')
        from psycopg.types.json import Jsonb
        with transaction.atomic():
            row = AuditLog.objects.filter(pk=audit_id).values('row_hash').first()
            if not row:
                raise CommandError(f'no audit row {audit_id}')
            detail = {'reason': reason, 'osUser': getpass.getuser()}
            with connection.cursor() as cur:       # records the acceptance and raises a security alert
                cur.execute('SELECT public.hj_accept_audit_row(%s, %s)', [audit_id, Jsonb(detail)])
            # The confirmation the verifier requires: an audit row with a MAC, which needs the data key.
            audit(ACCEPT_ACTION, 'audit_log', row_id=str(audit_id), after={**detail, 'rowHash': row['row_hash']})
        self.stdout.write(self.style.SUCCESS(f'row {audit_id} accepted'))
