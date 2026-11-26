"""
Move employee.pan_bidx to the derived PAN index under the active data key.

    manage.py rekey_pan_index --dry-run       how many rows are legacy, derived or derived under an older key version
    manage.py rekey_pan_index                 recompute them in batches (resumable: current rows are skipped)

Requires PAN_INDEX_SCHEME=derived on every process first, so new rows are written in the scheme the command moves the
old ones to. Duplicate checks consult every scheme throughout, so the order of rows does not matter.
"""
from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from hajiri.core.audit import audit
from hajiri.core.blind_index import derived_index, derived_scheme, is_current
from hajiri.core.crypto import field_cipher
from hajiri.db.models import Employee
from hajiri.people.profile import secret_aad


class Command(BaseCommand):
    help = 'Recompute the PAN blind index in the derived scheme under the active data key.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--batch-size', type=int, default=500)

    def handle(self, *args, **o):
        ring = field_cipher()
        # Install-wide on purpose: an operator command that moves every company's PAN index.
        rows = Employee.objects.filter(pan_enc__isnull=False).exclude(pan_bidx__startswith=f'k{ring.active}:')
        legacy = rows.exclude(pan_bidx__startswith='k').count()
        self.stdout.write(f'PAN index: {legacy} legacy, {rows.count() - legacy} under an older key version, '
                          f'{Employee.objects.filter(pan_bidx__startswith=f"k{ring.active}:").count()} current')
        if o['dry_run']:
            return
        if not derived_scheme():
            raise CommandError('set PAN_INDEX_SCHEME=derived on every process (and restart them) before moving rows')
        after, moved, bad = None, 0, 0
        while True:
            qs = rows.order_by('pk')
            if after is not None:
                qs = qs.filter(pk__gt=after)
            batch = list(qs.values('pk', 'pan_enc', 'pan_bidx')[:o['batch_size']])
            if not batch:
                break
            with transaction.atomic():
                n = 0
                for r in batch:
                    if is_current(r['pan_bidx'], ring):
                        continue
                    try:
                        pan = ring.decrypt(r['pan_enc'], secret_aad(str(r['pk']), 'pan'))
                    except Exception as e:      # noqa: BLE001  report and go on
                        bad += 1
                        self.stderr.write(f'  employee {r["pk"]}: {type(e).__name__}: {e}')
                        continue
                    n += Employee.objects.filter(pk=r['pk'], pan_bidx=r['pan_bidx']).update(
                        pan_bidx=derived_index(ring, pan))
                if n:
                    audit('rekey_pan_index', 'employee', after={'rows': n, 'keyVersion': ring.active})
                moved += n
            after = batch[-1]['pk']
        self.stdout.write(f'moved {moved} row(s) to the derived index' + (f'; {bad} failed' if bad else ''))
        if bad:
            raise SystemExit(1)
