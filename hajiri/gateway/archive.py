"""Raw payload archive. keeping less.

data/raw/<folder>/<YYYY-MM-DD>[.n].log: one file per terminal per UTC day; when a day file passes 50 MB the suffix
increments, up to MAX_FILES_PER_DAY. Each record is a header line, `--- <ISO time> <kind> <n>B` (then ` redacted=<k>`
when k values were removed), the n bytes of the body, and a newline.

The archive is for diagnosing punches and protocol problems, so it keeps each body without what it must not hold
(redact()): biometric templates, pictures, device passwords, card numbers and identity-document numbers become
`[removed <what> <n>B]`, and so do binary data and long base64 runs in any other field. A removed template, picture or
blob keeps a short SHA-256 (`[removed template 1234B sha256:<16 hex>]`) so the line stays traceable; a password, card
or ID number keeps none, being short enough to guess from its hash. The only copy of a template
Hajiri keeps is the sealed one in the database, stored with the employee's consent. Files are created 0600 and folders
0700 whatever the umask. `manage.py raw_archive` cleans files written before this release (scrub) and deletes old day
files (purge); with GATEWAY_RAW_RETENTION_DAYS set, the gateway deletes day files older than that itself, once a day,
after queueing an audit entry ("Raw archive").
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import stat
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from .jsutil import iso_ms

log = logging.getLogger('hajiri.gateway')

MAX_FILE_BYTES = 50 * 1024 * 1024
#: At most this many 50 MB files per device per day; beyond it bodies are dropped (disk-fill protection).
MAX_FILES_PER_DAY = 5
DAY_MS = 86_400_000
FILE_MODE = 0o600
DIR_MODE = 0o700
_NOFOLLOW = getattr(os, 'O_NOFOLLOW', 0)


def safe_serial(sn: str) -> str:
    """The folder name archives were written under before and the gateway's check that a serial names
    something: [A-Za-z0-9_-] kept, anything else '_', max 64 chars. Different serials could share a folder."""
    s = re.sub(r'[^A-Za-z0-9_-]', '_', sn)[:64]
    if re.fullmatch(r'_+', s):
        s = ''
    return s or 'unknown'


def archive_folder(sn: str) -> str:
    """A serial's folder: [A-Za-z0-9-] kept, every other byte (and a leading '-') written as _XX in hex, so no two
    serials share a folder (A.B, A:B and A_B no longer do) and none is '.', '..' or holds a separator. The gateway
    accepts serials of at most 64 characters; anything longer is cut there."""
    out = []
    for i, b in enumerate(sn.encode('utf-8')[:64]):
        ch = chr(b)
        keep = b < 128 and (ch.isalnum() or ch == '-') and not (i == 0 and ch == '-')
        out.append(ch if keep else f'_{b:02X}')
    return ''.join(out) or 'unknown'


# ------------------------------------------------------------------ what is removed
#: Tables whose bodies are pictures: an attendance photo, a user's photo, an enrolment photo.
PHOTO_TABLES = frozenset({'ATTPHOTO', 'USERPIC', 'BIOPHOTO'})

#: Fields whose values are never archived, matched anywhere in the field name, any case: ADMS key=value fields
#: (FP/FACE/BIODATA TMP=, USERPIC Content=, USER Passwd= and Card=, ID-card readers' IDNum=), JSON "key": "value" and
#: XML <key>value</key> (a Hikvision event's cardNo, pictureURL). The group named is the label of the marker.
_SECRET_KEY = re.compile(r'(?P<picture>content|photo|pic|image|faceurl)|(?P<template>tmp|templ|finger|palm|iris|vein|face)'
                         r'|(?P<password>passw|pwd)|(?P<card>card)|(?P<idnumber>idnum|idno)', re.IGNORECASE)
_REMOVED = re.compile(r'\[removed [a-z]+ \d+B(?: sha256:[0-9a-f]{16})?\]')
#: Labels whose marker carries the first 16 hex digits of the removed value's SHA-256, so an archived line can still be
#: matched to the template or picture a terminal sent. Passwords, card and ID numbers get none: they are short enough
#: that a hash would give them away.
_HASHED = frozenset({'template', 'picture', 'blob', 'binary'})
#: An ADMS field name, after an optional table word (`FP PIN`, `BIODATA Tmp`, `Card`).
_ADMS_KEY = re.compile(r'\s*(?:[A-Za-z]+\s+)?([A-Za-z_][A-Za-z0-9_]{0,40})\s*')
#: Field values of any length (a cap of 4,096 characters let a longer template through to the base64 rule).
#: Both scans are linear, and the JSON value's repeat is possessive (its alternatives cannot overlap, so giving back
#: characters can never find the closing quote), which keeps a long value from piling up backtracking state.
_JSON_FIELD = re.compile(r'"([A-Za-z_][A-Za-z0-9_]{0,63})"(\s*:\s*)"((?:[^"\\]|\\.)++)"')
_XML_FIELD = re.compile(r'<([A-Za-z_][\w.-]{0,63})>([^<]+)</\1>')
#: Base64 that no field rule caught: a run of 128 or more characters in a line, or a line of 64 or more (a template
#: wrapped over several lines). Nothing a terminal sends for a punch looks like this. JSON may escape the slash as
#: `\/`, so a backslash counts as part of a run (otherwise every escaped slash cut the run short).
_B64_RUN = re.compile(r'(?<![A-Za-z0-9+/_\\-])[A-Za-z0-9+/_\\-]{128,}={0,2}')    # tried once per run
_B64_LINE = re.compile(r'[A-Za-z0-9+/_\\-]{64,}={0,2}')
#: A line with any of these is binary (a picture), or text in an encoding that is not UTF-8 (shown as U+FFFD; a
#: single-byte charset the terminal declared turns bytes into C0 and C1 control characters instead).
_BINARY = re.compile('[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffd]')
_DELIMITER = re.compile(rb'(?:\r?\n)*(--[!-~]{1,70})\r?\n')
_PICTURE_PART = re.compile(r'picture|image', re.IGNORECASE)


def _secret_label(key: str) -> str | None:
    m = _SECRET_KEY.search(key)
    return m.lastgroup if m else None


def _marker(label: str, value: str | bytes) -> str:
    data = value.encode('utf-8') if isinstance(value, str) else bytes(value)
    digest = f' sha256:{hashlib.sha256(data).hexdigest()[:16]}' if label in _HASHED else ''
    return f'[removed {label} {len(data)}B{digest}]'


class _Count:
    def __init__(self):
        self.n = 0

    def marker(self, label: str, value: str | bytes) -> str:
        self.n += 1
        return _marker(label, value)


def _redact_line(line: str, c: _Count) -> str:
    cr = '\r' if line.endswith('\r') else ''
    line = line[:-1] if cr else line
    if _B64_LINE.fullmatch(line):
        return c.marker('blob', line) + cr
    if '=' in line:
        parts = line.split('\t')
        for i, part in enumerate(parts):
            key, sep, value = part.partition('=')
            name = _ADMS_KEY.fullmatch(key) if sep and value.strip() and len(key) <= 64 else None
            label = _secret_label(name.group(1)) if name else None
            if label and not _REMOVED.fullmatch(value.strip()):
                parts[i] = f'{key}={c.marker(label, value)}'
        line = '\t'.join(parts)
    if '"' in line:
        def json_field(m: re.Match) -> str:
            label = _secret_label(m.group(1))
            if not label or _REMOVED.fullmatch(m.group(3)):
                return m.group(0)
            return f'"{m.group(1)}"{m.group(2)}"{c.marker(label, m.group(3))}"'
        line = _JSON_FIELD.sub(json_field, line)
    if '<' in line:
        def xml_field(m: re.Match) -> str:
            label = _secret_label(m.group(1))
            if not label or _REMOVED.fullmatch(m.group(2)):
                return m.group(0)
            return f'<{m.group(1)}>{c.marker(label, m.group(2))}</{m.group(1)}>'
        line = _XML_FIELD.sub(xml_field, line)
    return _B64_RUN.sub(lambda m: c.marker('blob', m.group(0)), line) + cr


def _redact_text(data: bytes, c: _Count, *, binary_tail: bool) -> bytes:
    """Line by line. A binary line is removed; with binary_tail (pictures, Hikvision bodies) so is everything after it,
    so no fragment of a picture is left between its line breaks."""
    lines = data.decode('utf-8', 'replace').split('\n')
    out = []
    for i, line in enumerate(lines):
        if _BINARY.search(line):
            if binary_tail:
                out.append(c.marker('binary', '\n'.join(lines[i:])))
                break
            out.append(c.marker('binary', line))
            continue
        out.append(_redact_line(line, c))
    return '\n'.join(out).encode('utf-8')


def _redact_part(piece: bytes, c: _Count) -> bytes:
    """One part of a multipart body (between two delimiters): its headers kept, a picture part's data removed."""
    end, sep = piece.find(b'\r\n\r\n'), 4
    if end == -1:
        end, sep = piece.find(b'\n\n'), 2
    if end == -1:
        return _redact_text(piece, c, binary_tail=True)
    head, data = piece[:end + sep], piece[end + sep:]
    tail = b'\r\n' if data.endswith(b'\r\n') else b'\n' if data.endswith(b'\n') else b''
    data = data[:len(data) - len(tail)]
    if _PICTURE_PART.search(head.decode('utf-8', 'replace')):
        if _REMOVED.fullmatch(data.decode('utf-8', 'replace')):
            return piece
        return head + c.marker('picture', data).encode('utf-8') + tail
    return head + _redact_text(data, c, binary_tail=True) + tail


def _redact_multipart(data: bytes, c: _Count) -> bytes | None:
    m = _DELIMITER.match(data)
    if not m:
        return None
    delimiter = m.group(1)
    pieces = data.split(delimiter)
    out = [pieces[0]]
    for piece in pieces[1:]:
        if piece.startswith(b'--'):        # the closing delimiter, then an epilogue (normally empty)
            out.append(b'--' + _redact_text(piece[2:], c, binary_tail=True))
        else:
            out.append(_redact_part(piece, c))
    return delimiter.join(out)


def redact(kind: str, body: str | bytes) -> tuple[bytes, int]:
    """What the archive keeps of a body, and how many values it removed. Idempotent: a body redacted once comes back
    unchanged, with 0."""
    data = body.encode('utf-8') if isinstance(body, str) else bytes(body)
    c = _Count()
    hikvision = kind == 'hikvision'
    out = _redact_multipart(data, c) if hikvision else None
    if out is None:
        table = kind.partition(':')[2].upper()
        out = _redact_text(data, c, binary_tail=hikvision or table in PHOTO_TABLES)
    return out, c.n


def _clean_kind(kind: str) -> str:
    return re.sub(r'[^A-Za-z0-9:_.-]', '_', kind)[:48] or 'none'


def record_header(at: str, kind: str, length: int, redacted: int) -> bytes:
    return f'--- {at} {kind} {length}B{f" redacted={redacted}" if redacted else ""}\n'.encode('utf-8')


# ------------------------------------------------------------------ the files
_DAY_FILE = re.compile(r'(\d{4}-\d{2}-\d{2})(?:\.\d+)?\.log')


@dataclass(frozen=True)
class ArchiveFile:
    folder: str          # the folder's name, in either scheme (archive_folder, or the older safe_serial)
    name: str
    day: str             # YYYY-MM-DD (UTC), from the name
    path: str
    size: int
    mode: int


def serial_folders(root: str, sn: str) -> list[str]:
    """The folders holding a serial's day files, in both schemes: its own (archive_folder) and, when it differs, the one
    written before (safe_serial), which it may share with other serials that mapped to the same name."""
    return [n for n in dict.fromkeys([archive_folder(sn), safe_serial(sn)]) if os.path.isdir(os.path.join(root, n))]


def archive_files(root: str, folders: list[str] | None = None) -> list[ArchiveFile]:
    """Every day file of the archive (or of the named folders), oldest first. Links and anything not named like a day
    file are left alone."""
    out = []
    try:
        names = sorted(os.listdir(root)) if folders is None else sorted(folders)
    except FileNotFoundError:
        return []
    for folder in names:
        fpath = os.path.join(root, folder)
        if os.path.islink(fpath) or not os.path.isdir(fpath):
            continue
        for name in sorted(os.listdir(fpath)):
            m = _DAY_FILE.fullmatch(name)
            path = os.path.join(fpath, name)
            if not m or os.path.islink(path) or not os.path.isfile(path):
                continue
            st = os.stat(path)
            out.append(ArchiveFile(folder, name, m.group(1), path, st.st_size, stat.S_IMODE(st.st_mode)))
    return sorted(out, key=lambda f: (f.day, f.folder, f.name))


def purge_plan(root: str, keep_days: int, now_ms: int, folders: list[str] | None = None) -> tuple[str, list[ArchiveFile]]:
    """The day files a purge deletes: those dated before the cutoff, keep_days days before today (UTC); returns the
    cutoff too. keep_days=90 on 2026-11-16 keeps 2026-08-18 to 2026-11-16."""
    cutoff = iso_ms(now_ms - keep_days * DAY_MS)[:10]
    return cutoff, [f for f in archive_files(root, folders) if f.day < cutoff]


def summarise(files: list[ArchiveFile]) -> dict:
    """Counts per folder, for the audit entry and the dry run (never a body or a file's content)."""
    folders: dict[str, dict] = {}
    for f in files:
        s = folders.setdefault(f.folder, {'folder': f.folder, 'files': 0, 'bytes': 0, 'from': f.day, 'to': f.day})
        s['files'] += 1
        s['bytes'] += f.size
        s['from'], s['to'] = min(s['from'], f.day), max(s['to'], f.day)
    return {'files': len(files), 'bytes': sum(f.size for f in files), 'folders': list(folders.values())}


def delete_files(files: list[ArchiveFile]) -> tuple[int, list[str]]:
    """Delete the files and any folder they leave empty; (deleted, errors)."""
    deleted, errors = 0, []
    for f in files:
        try:
            os.unlink(f.path)
            deleted += 1
        except FileNotFoundError:
            pass
        except OSError as e:
            errors.append(f'{f.folder}/{f.name}: {e.strerror}')
    for folder in sorted({os.path.dirname(f.path) for f in files}):
        try:
            os.rmdir(folder)
        except OSError:
            pass                            # not empty (today's file, say)
    return deleted, errors


class RawArchive:
    """retention_days > 0 (GATEWAY_RAW_RETENTION_DAYS): the first record of each UTC day also deletes the day files
    older than that, once on_purge (the audit entry, Gateway wires it to its store) has accepted the summary."""

    def __init__(self, dir: str | None, *, retention_days: int = 0,
                 on_purge: Callable[[dict], None] | None = None):
        self.dir = dir
        self.dropped = 0
        self.retention_days = retention_days
        self.on_purge = on_purge
        self._lock = threading.Lock()
        self._tightened: set[str] = set()
        self._purged_day = ''

    def _tighten(self, path: str) -> None:
        """0700 for the archive's folders, once per process (older folders took the umask)."""
        if path not in self._tightened:
            try:
                os.chmod(path, DIR_MODE)
            except OSError:
                pass
            self._tightened.add(path)

    def append(self, sn: str, kind: str, body: str | bytes, now_ms: int | None = None) -> str | None:
        if not self.dir:
            return None
        now = int(time.time() * 1000) if now_ms is None else now_ms
        day = iso_ms(now)[:10]
        folder = os.path.join(self.dir, archive_folder(sn))
        if not os.path.abspath(folder).startswith(os.path.abspath(self.dir) + os.sep):
            return None
        data, removed = redact(kind, body)
        record = record_header(iso_ms(now), _clean_kind(kind), len(data), removed) + data + b'\n'
        with self._lock:
            try:
                written = self._write(folder, day, record)
            except OSError:
                written = None
            if written is None:
                self.dropped += 1
            if self.retention_days > 0 and day != self._purged_day:
                self._purged_day = day
                self._purge(now)
        return written

    def _write(self, folder: str, day: str, record: bytes) -> str | None:
        os.makedirs(self.dir, mode=DIR_MODE, exist_ok=True)
        os.makedirs(folder, mode=DIR_MODE, exist_ok=True)
        self._tighten(self.dir)
        self._tighten(folder)
        n = 0
        file = os.path.join(folder, f'{day}.log')
        while os.path.exists(file) and os.stat(file).st_size >= MAX_FILE_BYTES:
            n += 1
            if n >= MAX_FILES_PER_DAY:
                return None
            file = os.path.join(folder, f'{day}.{n}.log')
        fd = os.open(file, os.O_WRONLY | os.O_APPEND | os.O_CREAT | _NOFOLLOW, FILE_MODE)
        try:
            try:
                os.fchmod(fd, FILE_MODE)        # a file made before took the umask
            except OSError:
                pass
            view = memoryview(record)
            while view:
                view = view[os.write(fd, view):]
        finally:
            os.close(fd)
        return file

    def _purge(self, now: int) -> None:
        """GATEWAY_RAW_RETENTION_DAYS. Nothing is deleted unless the audit entry was queued first."""
        try:
            cutoff, files = purge_plan(self.dir, self.retention_days, now)
            if not files:
                return
            if self.on_purge is None:
                log.warning('raw archive retention is set but nothing records the audit entry: nothing deleted')
                return
            summary = {'keepDays': self.retention_days, 'before': cutoff, 'automatic': True, **summarise(files)}
            self.on_purge(summary)
            deleted, errors = delete_files(files)
            log.info('raw archive: deleted %s day files dated before %s', deleted, cutoff)
            for e in errors:
                log.warning('raw archive: could not delete %s', e)
        except Exception:  # noqa: BLE001 - a purge problem never costs a device its answer
            log.exception('raw archive retention failed; nothing more was deleted')


# ------------------------------------------------------------------ reading back (manage.py raw_archive scrub)
_HEADER = re.compile(rb'--- (\S+) (.*) (\d+)B(?: redacted=(\d+))?')


@dataclass
class Record:
    at: str
    kind: str
    redacted: int
    body: bytes
    raw: bytes                  # the record as it stands in the file, header and final newline included


def _header_at(data: bytes, pos: int) -> tuple[re.Match, int] | None:
    """A header line at pos whose byte count lines up with the next newline: (match, end of the record)."""
    nl = data.find(b'\n', pos)
    if nl == -1:
        return None
    m = _HEADER.fullmatch(data, pos, nl)
    if not m:
        return None
    end = nl + 1 + int(m.group(3))
    if data[end:end + 1] != b'\n':
        return None
    return m, end + 1


def read_records(data: bytes) -> Iterator[Record | bytes]:
    """The records of a day file, in order. Bytes that are not a whole record (a write cut short) come back as bytes,
    up to the next header that lines up."""
    pos = 0
    while pos < len(data):
        found = _header_at(data, pos)
        if found:
            m, end = found
            body_start = data.find(b'\n', pos) + 1
            yield Record(m.group(1).decode('utf-8', 'replace'), m.group(2).decode('utf-8', 'replace'),
                         int(m.group(4) or 0), data[body_start:end - 1], data[pos:end])
            pos = end
            continue
        nxt = pos
        while True:
            nxt = data.find(b'\n--- ', nxt + 1)
            if nxt == -1 or _header_at(data, nxt + 1):
                break
        stop = len(data) if nxt == -1 else nxt + 1
        yield data[pos:stop]
        pos = stop


def scrub_bytes(data: bytes) -> tuple[bytes, dict]:
    """A day file as it would be written today, and what changed. Records that need nothing keep their bytes."""
    out: list[bytes] = []
    stats = {'records': 0, 'redactedRecords': 0, 'removedValues': 0, 'unparsedChunks': 0}
    for r in read_records(data):
        if isinstance(r, bytes):
            c = _Count()
            cleaned = _redact_text(r, c, binary_tail=True)
            stats['unparsedChunks'] += 1
            stats['removedValues'] += c.n
            out.append(cleaned if c.n else r)
            continue
        stats['records'] += 1
        body, n = redact(r.kind, r.body)
        if not n:
            out.append(r.raw)
            continue
        stats['redactedRecords'] += 1
        stats['removedValues'] += n
        out.append(record_header(r.at, r.kind, len(body), r.redacted + n) + body + b'\n')
    return b''.join(out), stats
