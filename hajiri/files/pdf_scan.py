"""
Refuse PDFs with active content before anyone at HR opens them (public careers CVs).

A CV needs text, fonts, images and links, nothing that runs. The scan reads every PDF name in the file's structure
(everything but stream contents, decoding `#xx` escapes, which hide `/JavaScript` as `/J#61vaScript`) and in each
object stream (/ObjStm, where newer files keep their dictionaries, inflated), and refuses:

- scripts and automatic actions: /JavaScript, /JS, /AA (actions on open, close, focus...), /Launch, /SubmitForm,
  /ImportData, /GoToR and /GoToE (open other files), /RichMedia and XFA forms;
- attachments: /EmbeddedFile(s) and /FileAttachment annotations;
- encryption (/Encrypt), because an encrypted file cannot be checked.

Links (/URI) and the usual "open at page 1" (/OpenAction to a page) stay allowed. Page content, images and fonts are
not read as structure, so their bytes cannot be mistaken for names. An object stream packed with anything but Flate is
refused (it could hide dictionaries), and decompression is bounded, so a small "zip bomb" cannot exhaust memory. This
is a filter, not a sanitiser or an antivirus; uploads are still served with nosniff and a sandbox policy.

    from hajiri.files.pdf_scan import pdf_problem
    problem = pdf_problem(data)   # None, or the reason to show the person
"""
from __future__ import annotations

import re
import zlib

ACTIVE_NAMES = frozenset({
    'JavaScript', 'JS', 'AA', 'Launch', 'SubmitForm', 'ImportData', 'GoToR', 'GoToE', 'RichMedia', 'XFA',
    'EmbeddedFile', 'EmbeddedFiles', 'FileAttachment',
})
MAX_INFLATED_TOTAL = 16 * 1024 * 1024
MAX_STREAMS = 5000

ACTIVE = ('This PDF contains active content (scripts, automatic actions or attached files). Save or print it again '
          'as a plain PDF and attach that.')
ENCRYPTED = 'This PDF is password-protected or encrypted. Attach a PDF without a password.'
TOO_COMPLEX = 'This PDF could not be checked. Save or print it again as a plain PDF and attach that.'

# A PDF name: '/' followed by regular characters (anything but white space and the delimiters ()<>[]{}/%).
_NAME = re.compile(rb'/([^\s()<>\[\]{}/%]+)')
_HEX = re.compile(rb'#([0-9A-Fa-f]{2})')
_STREAM = re.compile(rb'stream\r?\n')
_ENDSTREAM = b'endstream'


class _TooBig(Exception):
    pass


def _names(chunk: bytes):
    for m in _NAME.finditer(chunk):
        yield _HEX.sub(lambda h: bytes([int(h[1], 16)]), m[1])


def _check_names(chunk: bytes) -> str | None:
    for raw in _names(chunk):
        name = raw.decode('latin-1')
        if name == 'Encrypt':
            return ENCRYPTED
        if name in ACTIVE_NAMES:
            return ACTIVE
    return None


def _inflate(data: bytes, budget: list[int]) -> bytes:
    """Decompress one Flate stream within the remaining budget (bytes); a damaged stream yields what it gave."""
    d = zlib.decompressobj()
    out = bytearray()
    chunk = data
    while chunk:
        try:
            piece = d.decompress(chunk, budget[0] + 1)
        except zlib.error:
            break
        out += piece
        budget[0] -= len(piece)
        if budget[0] < 0:
            raise _TooBig
        chunk = d.unconsumed_tail
        if not piece and not chunk:
            break
    return bytes(out)


_OTHER_FILTERS = frozenset({'LZWDecode', 'LZW', 'ASCII85Decode', 'A85', 'ASCIIHexDecode', 'AHx', 'RunLengthDecode', 'RL',
                            'CCITTFaxDecode', 'CCF', 'JBIG2Decode', 'DCTDecode', 'DCT', 'JPXDecode', 'Crypt'})


def _split(data: bytes):
    """The file's structure (all bytes outside stream contents) and its streams as (dictionary, contents)."""
    structure, streams = [], []
    pos = 0
    while True:
        m = _STREAM.search(data, pos)
        if not m:
            break
        end = data.find(_ENDSTREAM, m.end())
        if end < 0:
            break
        if len(streams) >= MAX_STREAMS:
            raise _TooBig
        structure.append(data[pos:m.start()])
        head_start = data.rfind(b'obj', pos, m.start())
        streams.append((data[head_start if head_start >= 0 else pos:m.start()], data[m.end():end]))
        pos = end + len(_ENDSTREAM)
    structure.append(data[pos:])
    return b'\n'.join(structure), streams


def pdf_problem(data: bytes) -> str | None:
    """Why this PDF is refused, or None when no active content was found."""
    budget = [MAX_INFLATED_TOTAL]
    try:
        structure, streams = _split(data)
        problem = _check_names(structure)
        if problem:
            return problem
        for head, body in streams:
            names = {n.decode('latin-1') for n in _names(head)}
            if 'ObjStm' not in names:
                continue
            if names & _OTHER_FILTERS:
                return TOO_COMPLEX
            inner = _inflate(body, budget) if names & {'FlateDecode', 'Fl'} else body
            problem = _check_names(inner)
            if problem:
                return problem
    except _TooBig:
        return TOO_COMPLEX
    return None
