"""
Re-encrypt stored ciphertexts with the active data key.

    manage.py reencrypt_data --dry-run             what each column holds, by key version; nothing is written
    manage.py reencrypt_data                       re-encrypt everything not yet under the active version
    manage.py reencrypt_data --only employee app_user.totp_secret_enc --batch-size 100 --max-batches 5

Resumable: a row already under the active version is skipped, so stopping (Ctrl+C finishes the current batch first,
--max-batches stops after that many) and running the command again carries on where it stopped. Each batch is its own
transaction; each row is decrypted, re-encrypted, decrypted again and compared before it is written, and written only if
nobody changed it meanwhile. After a column is done a random sample of its rows is decrypted again. Biometric templates
are sealed to the template public key instead (they are never decrypted by the application; see hajiri.core.sealing).
Exit status: 0 when everything is readable and done, 1 when a row failed, 2 when a key version in use is not configured.
"""
from __future__ import annotations

import signal

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from hajiri.core.audit import audit
from hajiri.core.crypto import field_cipher
from hajiri.core.encrypted_columns import COLUMNS, EncryptedColumn, find

_FIRST_UUID = '00000000-0000-0000-0000-000000000000'


def version_counts(col: EncryptedColumn) -> dict[int, int]:
    """{first byte: rows} for the column's non-empty values (empty values are shredded templates)."""
    with connection.cursor() as cur:
        cur.execute(f'SELECT get_byte({col.column}, 0), count(*) FROM {col.table} '
                    f'WHERE {col.column} IS NOT NULL AND length({col.column}) > 0 GROUP BY 1 ORDER BY 1')
        return {int(v): int(n) for v, n in cur.fetchall()}


def _select(col: EncryptedColumn, where: str, params: list, tail: str) -> list[dict]:
    names = list(dict.fromkeys((col.pk, *col.fields, col.column)))
    with connection.cursor() as cur:
        cur.execute(f'SELECT {", ".join(names)} FROM {col.table} WHERE {col.column} IS NOT NULL '
                    f'AND length({col.column}) > 0 AND {where} {tail}', params)
        return [dict(zip(names, row)) for row in cur.fetchall()]


class Command(BaseCommand):
    help = 'Re-encrypt stored ciphertexts with the active data key (resumable; --dry-run first).'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Report key versions in use; write nothing.')
        parser.add_argument('--only', nargs='*', metavar='TABLE[.COLUMN]', help='Limit to these tables or columns.')
        parser.add_argument('--batch-size', type=int, default=200)
        parser.add_argument('--max-batches', type=int, default=0, help='Stop after this many batches (0: no limit).')
        parser.add_argument('--sample', type=int, default=20, help='Rows per column decrypted again at the end.')

    def handle(self, *args, **o):
        try:
            columns = find(o['only'])
        except ValueError as e:
            raise CommandError(str(e)) from None
        ring = field_cipher()
        self.stop = False
        if not o['dry_run']:
            for sig in (signal.SIGINT, signal.SIGTERM):
                signal.signal(sig, self._interrupt)
        self.stdout.write(f'data key versions configured: {ring.versions}; active: {ring.active}')
        missing = self._report(columns, ring)
        if missing:
            self.stderr.write(self.style.ERROR(
                f'key version(s) {sorted(missing)} are in use but not configured: those rows cannot be read. Add the '
                'key(s) back to DATA_ENCRYPTION_KEY / DATA_ENCRYPTION_KEYS before going on.'))
            raise SystemExit(2)
        if o['dry_run']:
            return
        failed = 0
        batches_left = o['max_batches'] or None
        for col in columns:
            if self.stop or batches_left == 0:
                break
            done, bad, batches_left = self._column(col, ring, o['batch_size'], batches_left)
            failed += bad
            if done is not None:
                failed += self._verify_sample(col, ring, o['sample'])
        if self.stop or batches_left == 0:
            self.stdout.write(self.style.WARNING('stopped before the end; run the command again to carry on'))
        elif not failed:
            self.stdout.write(self.style.SUCCESS('every column is under the active key version'))
        if failed:
            self.stderr.write(self.style.ERROR(f'{failed} row(s) could not be re-encrypted or read; see above'))
            raise SystemExit(1)

    def _interrupt(self, signum, frame):
        self.stop = True
        self.stdout.write('stopping after the current batch ...')

    def _report(self, columns: list[EncryptedColumn], ring) -> set[int]:
        missing: set[int] = set()
        for col in columns:
            counts = version_counts(col)
            for v in counts:
                if col.kind == 'template' and v >= 0x80:
                    continue                    # sealed to the template public key (hajiri.core.sealing)
                if v not in ring.versions:
                    missing.add(v)
            shown = ', '.join(f'{"sealed" if v >= 0x80 else f"v{v}"}: {n}' for v, n in counts.items()) or 'empty'
            self.stdout.write(f'  {col.label:40} {shown}')
        return missing

    def _rewrap(self, col: EncryptedColumn, ring, blob: bytes, aad: str) -> bytes | None:
        """The row's new ciphertext, or None when it is already current."""
        if col.kind == 'template':
            from hajiri.core.sealing import reseal_template
            return reseal_template(blob, aad, ring)
        if blob[0] == ring.active:
            return None
        plain = ring.decrypt(blob, aad)
        new = ring.encrypt(plain, aad)
        if ring.decrypt(new, aad) != plain:
            raise ValueError('the new ciphertext did not decrypt to the same value')
        return new

    def _pending(self, col: EncryptedColumn, ring, after: str, limit: int) -> list[dict]:
        if col.kind == 'template':
            from hajiri.core.sealing import template_needs_reseal_sql
            where, params = template_needs_reseal_sql(col.column, ring)
        else:
            where, params = f'get_byte({col.column}, 0) <> %s', [ring.active]
        return _select(col, f'{where} AND {col.pk} > %s', [*params, after], f'ORDER BY {col.pk} LIMIT {int(limit)}')

    def _column(self, col: EncryptedColumn, ring, size: int, batches_left: int | None):
        after, rewritten, bad = _FIRST_UUID, 0, 0
        while not self.stop and batches_left != 0:
            rows = self._pending(col, ring, after, size)
            if not rows:
                break
            with transaction.atomic():
                n = 0
                for r in rows:
                    blob = bytes(r[col.column])
                    try:
                        new = self._rewrap(col, ring, blob, col.aad(r))
                    except Exception as e:     # noqa: BLE001  report every bad row and go on
                        bad += 1
                        self.stderr.write(f'  {col.label} {r[col.pk]}: {type(e).__name__}: {e}')
                        continue
                    if new is None:
                        continue
                    with connection.cursor() as cur:
                        cur.execute(f'UPDATE {col.table} SET {col.column} = %s WHERE {col.pk} = %s AND {col.column} = %s',
                                    [new, r[col.pk], blob])
                        n += cur.rowcount     # 0: changed by the application meanwhile; it was written under the active key
                if n:
                    audit('reencrypt', col.table, after={'column': col.column, 'rows': n, 'keyVersion': ring.active})
                rewritten += n
            after = str(rows[-1][col.pk])
            if batches_left is not None:
                batches_left -= 1
        finished = not self.stop and batches_left != 0
        self.stdout.write(f'  {col.label:40} rewritten {rewritten}' + ('' if finished else ' (stopped)')
                          + (f', {bad} failed' if bad else ''))
        return (rewritten if finished else None), bad, batches_left

    def _verify_sample(self, col: EncryptedColumn, ring, k: int) -> int:
        if col.kind == 'template' or k <= 0:
            return 0                            # templates are never decrypted by the application
        bad = 0
        for r in _select(col, 'TRUE', [], f'ORDER BY random() LIMIT {int(k)}'):
            try:
                ring.decrypt(bytes(r[col.column]), col.aad(r))
            except Exception as e:              # noqa: BLE001
                bad += 1
                self.stderr.write(f'  sample {col.label} {r[col.pk]}: {type(e).__name__}: {e}')
        return bad


__all__ = ['COLUMNS', 'Command', 'version_counts']
