"""
Optional virus scan of uploads with a ClamAV daemon (clamd), off unless CLAMAV_URL is set:

    CLAMAV_URL=tcp://127.0.0.1:3310          # or unix:///run/clamav/clamd.ctl

Hajiri does not install or run ClamAV; point CLAMAV_URL at a clamd you run. When it is set, every upload is streamed
to it (the INSTREAM command) before it is stored. A file it reports as infected is refused, and so is every upload
while it cannot be reached or answers with an error (fail closed: a scanner that was asked for must not be skipped
silently). Without CLAMAV_URL nothing is scanned, and the other upload checks (types from the bytes, PDF active
content, images re-encoded) still apply.
"""
from __future__ import annotations

import logging
import socket
import struct
from urllib.parse import urlparse

from django.conf import settings

from hajiri.core.errors import BadRequestError

log = logging.getLogger('hajiri.files')

CHUNK = 64 * 1024
TIMEOUT_S = 30
INFECTED = 'This file was refused by the virus scanner.'
UNAVAILABLE = 'The file could not be checked for viruses just now. Try again in a few minutes.'


def _connect(url: str) -> socket.socket:
    u = urlparse(url)
    if u.scheme == 'unix':
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(TIMEOUT_S)
        s.connect(u.path)
        return s
    if u.scheme == 'tcp' and u.hostname:
        return socket.create_connection((u.hostname, u.port or 3310), timeout=TIMEOUT_S)
    raise ValueError('CLAMAV_URL must be tcp://host:port or unix:///path/to/clamd.sock')


def scan_reply(url: str, data: bytes) -> str:
    """clamd's answer for these bytes, e.g. 'stream: OK' or 'stream: Eicar-Signature FOUND'."""
    with _connect(url) as s:
        s.sendall(b'zINSTREAM\0')
        for i in range(0, len(data), CHUNK):
            part = data[i:i + CHUNK]
            s.sendall(struct.pack('!I', len(part)) + part)
        s.sendall(struct.pack('!I', 0))
        reply = b''
        while not reply.endswith(b'\0') and len(reply) < 4096:
            got = s.recv(4096)
            if not got:
                break
            reply += got
    return reply.rstrip(b'\0').decode('utf-8', 'replace').strip()


def scan(data: bytes) -> None:
    """Raise BadRequestError if the configured scanner finds something or cannot answer; nothing when not configured."""
    url = getattr(settings, 'CLAMAV_URL', '') or ''
    if not url:
        return
    try:
        reply = scan_reply(url, data)
    except (OSError, ValueError) as e:
        log.error('virus scanner unavailable (%s): upload refused', type(e).__name__)
        raise BadRequestError(UNAVAILABLE) from None
    if reply.endswith('FOUND'):
        log.warning('virus scanner refused an upload: %s', reply.removeprefix('stream:').strip()[:200])
        raise BadRequestError(INFECTED)
    if not reply.endswith('OK'):
        log.error('virus scanner error (%s): upload refused', reply[:200])
        raise BadRequestError(UNAVAILABLE)
