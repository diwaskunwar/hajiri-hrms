"""The gateway's raw archive ("Raw archive").

    manage.py raw_archive scrub [--dir PATH] [--serial SN] [--include-today] [--apply]
    manage.py raw_archive purge --keep-days N [--dir PATH] [--serial SN] [--apply]

scrub rewrites the day files written before payloads were removed, as the gateway writes them now: templates, pictures,
device passwords, card and ID numbers removed, every other byte of every record kept. It also sets the folders to 0700
and the files to 0600. purge deletes the day files dated more than N days before today (UTC).

Without --apply both only report what they would do, in counts per folder, and change nothing. With --apply an audit
entry is queued first (the worker appends it to the audit log within a minute), and nothing changes if it cannot be.
--serial limits either to one terminal's folders, under both folder schemes (archive.serial_folders).
The folder is GATEWAY_RAW_DIR as the gateway reads it, unless --dir names another. Run the command where the archive
is: on the gateway's host. Today's files belong to the
running gateway, so scrub leaves them alone unless --include-today is given (use it only when the gateway is stopped).
"""
from __future__ import annotations

import os
import tempfile
import time

from django.core.management.base import BaseCommand, CommandError

from hajiri.gateway.archive import (DIR_MODE, FILE_MODE, ArchiveFile, archive_files, delete_files, purge_plan,
                                    scrub_bytes, serial_folders, summarise)
from hajiri.gateway.jsutil import iso_ms


def _size(n: int) -> str:
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024 or unit == 'GB':
            return f'{n:.0f} {unit}' if unit == 'B' else f'{n:.1f} {unit}'
        n /= 1024
    return f'{n} B'


class Command(BaseCommand):
    help = "Clean (scrub) or delete old day files of (purge) the gateway's raw archive. Only a report unless --apply."

    def add_arguments(self, parser):
        parser.add_argument('action', choices=('scrub', 'purge'))
        parser.add_argument('--dir', help='the archive folder (default: GATEWAY_RAW_DIR as the gateway reads it)')
        parser.add_argument('--serial', help="only this terminal's folders (in either folder scheme)")
        parser.add_argument('--keep-days', type=int, help='purge: keep the day files of the last N days (N >= 1)')
        parser.add_argument('--include-today', action='store_true',
                            help="scrub: include today's files too (only when the gateway is stopped)")
        parser.add_argument('--apply', action='store_true', help='make the change (default: only report it)')

    def handle(self, *args, **o):
        root = o['dir'] or self._configured_dir()
        if not os.path.isdir(root):
            self.stdout.write(f'No archive folder at {root}; nothing to do.')
            return
        root = os.path.realpath(root)
        now = int(time.time() * 1000)
        folders = None
        if o['serial']:
            folders = serial_folders(root, o['serial'])
            self.stdout.write(f"terminal {o['serial']}: folders {', '.join(folders) or 'none'}")
        if o['action'] == 'purge':
            if o['keep_days'] is None or o['keep_days'] < 1:
                raise CommandError('purge needs --keep-days N, at least 1')
            self._purge(root, o['keep_days'], now, o['apply'], folders)
        else:
            self._scrub(root, now, o['include_today'], o['apply'], folders)

    @staticmethod
    def _configured_dir() -> str:
        from hajiri.gateway.config import gateway_environ, load_config
        from hajiri.gateway.runtime import raw_archive_dir
        env, origin = gateway_environ()
        try:
            return str(raw_archive_dir(load_config(env), origin))
        except ValueError as e:
            raise CommandError(str(e)) from e

    @staticmethod
    def _audit(action: str, summary: dict) -> None:
        """Queued like the gateway's own entries (the gateway's database role may write the queue; no data key needed)."""
        from django.db import DatabaseError

        from hajiri.gateway.store import PostgresStore
        try:
            PostgresStore().audit_archive(action, summary)
        except DatabaseError as e:
            raise CommandError(f'The audit entry could not be queued ({type(e).__name__}); nothing was changed.') from e

    def _folders(self, rows: list[dict], columns: tuple[str, ...]) -> None:
        for r in rows:
            self.stdout.write('  ' + '  '.join(f'{c}={r[c]}' for c in columns))

    # ------------------------------------------------------------------ purge
    def _purge(self, root: str, keep_days: int, now: int, apply: bool, only: list[str] | None) -> None:
        cutoff, files = purge_plan(root, keep_days, now, only)
        summary = {'dir': root, 'keepDays': keep_days, 'before': cutoff, **summarise(files)}
        self.stdout.write(f'purge {root}: {summary["files"]} day files ({_size(summary["bytes"])}) dated before {cutoff} '
                          f'(keeping {keep_days} days)')
        self._folders(summary['folders'], ('folder', 'files', 'bytes', 'from', 'to'))
        if not files:
            self.stdout.write('Nothing to delete.')
            return
        if not apply:
            self.stdout.write('Dry run: nothing was deleted. Run again with --apply to delete these files.')
            return
        self._audit('raw_archive.purge', summary)
        deleted, errors = delete_files(files)
        for e in errors:
            self.stderr.write(f'could not delete {e}')
        self.stdout.write(f'Deleted {deleted} day files; the audit entry is queued.')
        if errors:
            raise CommandError(f'{len(errors)} files could not be deleted (listed above); run the purge again.')

    # ------------------------------------------------------------------ scrub
    def _scrub(self, root: str, now: int, include_today: bool, apply: bool, only: list[str] | None) -> None:
        today = iso_ms(now)[:10]
        files = archive_files(root, only)
        folders = sorted({os.path.dirname(f.path) for f in files} | {os.path.join(root, n) for n in only or ()})
        loose_dirs = [d for d in [root, *folders] if os.stat(d).st_mode & 0o077]
        loose_files = [f for f in files if f.mode & 0o077]
        totals = {'records': 0, 'redactedRecords': 0, 'removedValues': 0, 'unparsedChunks': 0}
        changed: list[ArchiveFile] = []
        skipped, before, after, errors = 0, 0, 0, []
        per_folder: dict[str, dict] = {}
        for f in files:
            if f.day >= today and not include_today:
                skipped += 1
                continue
            try:
                with open(f.path, 'rb') as fh:
                    data = fh.read()
            except OSError as e:
                errors.append(f'{f.folder}/{f.name}: {e.strerror}')
                continue
            new, stats = scrub_bytes(data)
            for k in totals:
                totals[k] += stats[k]
            before, after = before + len(data), after + len(new)
            if new != data:
                changed.append(f)
                row = per_folder.setdefault(f.folder, {'folder': f.folder, 'files': 0, 'removedValues': 0})
                row['files'] += 1
                row['removedValues'] += stats['removedValues']
        summary = {'dir': root, 'files': len(files), 'changedFiles': len(changed), **totals, 'bytesBefore': before,
                   'bytesAfter': after, 'skippedToday': skipped, 'looseFolders': len(loose_dirs),
                   'looseFiles': len(loose_files), 'folders': list(per_folder.values())}
        self.stdout.write(f'scrub {root}: {len(files)} day files, {totals["records"]} records; {len(changed)} files need '
                          f'cleaning ({totals["removedValues"]} values to remove, {totals["unparsedChunks"]} damaged '
                          f'stretches checked); {len(loose_dirs)} folders and {len(loose_files)} files readable by others')
        self._folders(summary['folders'], ('folder', 'files', 'removedValues'))
        if skipped:
            self.stdout.write(f"{skipped} of today's files left to the running gateway (--include-today when it is stopped).")
        for e in errors:
            self.stderr.write(f'could not read {e}')
        if not (changed or loose_dirs or loose_files):
            self.stdout.write('Nothing to do.')
            return
        if not apply:
            self.stdout.write('Dry run: nothing was changed. Run again with --apply to clean these files.')
            return
        self._audit('raw_archive.scrub', summary)
        for f in changed:
            try:
                self._rewrite(f.path)
            except OSError as e:
                errors.append(f'{f.folder}/{f.name}: {e.strerror}')
                self.stderr.write(f'could not rewrite {f.folder}/{f.name}: {e.strerror}')
        for d in [root, *folders]:
            self._chmod(d, DIR_MODE, errors)
        for f in archive_files(root, only):
            self._chmod(f.path, FILE_MODE, errors)
        self.stdout.write(f'Cleaned {len(changed)} files; folders are 0700 and files 0600. The audit entry is queued.')
        if errors:
            raise CommandError(f'{len(errors)} files could not be read or changed (listed above).')

    @staticmethod
    def _rewrite(path: str) -> None:
        """Read again (not kept in memory since the report), cleaned into a new file beside it, then swapped in."""
        with open(path, 'rb') as fh:
            data = fh.read()
        new, _ = scrub_bytes(data)
        if new == data:
            return
        fd, tmp = tempfile.mkstemp(prefix='.scrub-', suffix='.tmp', dir=os.path.dirname(path))
        try:
            with os.fdopen(fd, 'wb') as out:
                out.write(new)
                out.flush()
                os.fsync(out.fileno())
            os.chmod(tmp, FILE_MODE)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @staticmethod
    def _chmod(path: str, mode: int, errors: list[str]) -> None:
        try:
            os.chmod(path, mode)
        except OSError as e:
            errors.append(f'{path}: {e.strerror}')
