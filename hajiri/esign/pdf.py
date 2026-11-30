"""
The PDF side of e-signatures: the signing certificate, the audit-trail page and the signed PDF.

A completed request becomes one PDF:

1. the original, byte for byte (everything after it is an incremental update, so the original's SHA-256 can be checked
   against the first bytes of the result);
2. an appended audit-trail page: the request, the original's SHA-256, and each signer with their time, address and
   the Ed25519 approval signature Hajiri recorded when they signed;
3. one PAdES signature per signer, in signing order, each a visible field at the box HR placed, drawn with the
   signature the person made and "Signed by <name>, <time>".

The certificate. By default the PDF signatures use an ECDSA P-256 key derived from the data key (HKDF purpose
'document-signing', like the approval key in hajiri.core.signing), so nothing new needs storing and the key is never in
the database. Its certificate is self-signed: PDF readers show the signatures as intact but from an unknown signer
until the certificate is trusted. For signatures trusted outside the company (a certificate from a licensed
certifying authority under Nepal's Electronic Transactions Act), set ESIGN_PKCS12_FILE (and ESIGN_PKCS12_PASSWORD) to
that certificate and key; it is used instead.

Pure functions of bytes in, bytes out; no Django models here (services.py does the records).
"""
from __future__ import annotations

import hashlib
import io
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache

from asn1crypto import keys as asn1_keys
from asn1crypto import x509 as asn1_x509
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from pyhanko.pdf_utils import generic
from pyhanko.pdf_utils.images import PdfImage
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.pdf_utils.layout import AxisAlignment, Margins, SimpleBoxLayoutRule
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign import fields, signers
from pyhanko.stamp import StaticStampStyle
from pyhanko_certvalidator.registry import SimpleCertificateStore

ORG_NAME = os.environ.get('ESIGN_ORG_NAME', 'Hulas Group')
_P256_ORDER = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


# ---------------------------------------------------------------- signing identity

@dataclass(frozen=True)
class Identity:
    key: object                  # cryptography private key
    cert: x509.Certificate
    chain: tuple[x509.Certificate, ...]
    source: str                  # 'derived' or 'pkcs12'

    @property
    def fingerprint(self) -> str:
        return self.cert.fingerprint(hashes.SHA256()).hex()


def _derived_identity(subkey: bytes, version: int) -> Identity:
    scalar = int.from_bytes(hashlib.sha256(b'hajiri/esign/p256\x00' + subkey).digest(), 'big') % (_P256_ORDER - 1) + 1
    key = ec.derive_private_key(scalar, ec.SECP256R1())
    name = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, f'{ORG_NAME} e-Signature (Hajiri)'),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, ORG_NAME),
        x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, f'data key v{version}'),
    ])
    pub = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(int.from_bytes(hashlib.sha256(pub).digest()[:16], 'big') >> 1)
            .not_valid_before(datetime(2025, 1, 1, tzinfo=timezone.utc))
            .not_valid_after(datetime(2045, 1, 1, tzinfo=timezone.utc))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=True, key_encipherment=False,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                         crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
            .sign(key, hashes.SHA256()))
    return Identity(key, cert, (), 'derived')


@lru_cache(maxsize=4)
def _pkcs12_identity(path: str, password: str) -> Identity:
    with open(path, 'rb') as f:
        key, cert, extra = pkcs12.load_key_and_certificates(f.read(), password.encode() if password else None)
    if key is None or cert is None:
        raise ValueError(f'{path} does not hold a private key and certificate')
    return Identity(key, cert, tuple(extra or ()), 'pkcs12')


@lru_cache(maxsize=8)
def _derived_cached(subkey: bytes, version: int) -> Identity:
    return _derived_identity(subkey, version)


def signing_identity() -> Identity:
    """ESIGN_PKCS12_FILE when set, else the key derived from the active data key."""
    path = os.environ.get('ESIGN_PKCS12_FILE', '').strip()
    if path:
        return _pkcs12_identity(path, os.environ.get('ESIGN_PKCS12_PASSWORD', ''))
    from hajiri.core.crypto import field_cipher
    ring = field_cipher()
    return _derived_cached(ring.subkey('document-signing'), ring.active)


def _pyhanko_signer(identity: Identity) -> signers.SimpleSigner:
    der = lambda c: asn1_x509.Certificate.load(c.public_bytes(serialization.Encoding.DER))  # noqa: E731
    key = asn1_keys.PrivateKeyInfo.load(identity.key.private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return signers.SimpleSigner(signing_cert=der(identity.cert), signing_key=key,
                                cert_registry=SimpleCertificateStore.from_certs([der(c) for c in identity.chain]))


# ---------------------------------------------------------------- reading the original

def page_sizes(data: bytes) -> list[tuple[float, float]]:
    """(width, height) in points of each page's visible area, for the placement editor."""
    reader = PdfFileReader(io.BytesIO(data), strict=False)
    return [_box(reader.root['/Pages'], reader, i)[2:] for i in range(_page_count(reader))]


def _page_count(reader: PdfFileReader) -> int:
    return int(reader.root['/Pages']['/Count'])


def _box(_pages, reader: PdfFileReader, index: int) -> tuple[float, float, float, float]:
    """(x0, y0, width, height) of the page's crop box (media box when it has none)."""
    page, _ = reader.find_page_for_modification(index)
    page = page.get_object()
    box = None
    node = page
    while node is not None and box is None:
        box = node.get('/CropBox') or node.get('/MediaBox')
        node = node.get('/Parent')
        node = node.get_object() if node is not None else None
    x0, y0, x1, y1 = (float(v) for v in box)
    return min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)


def check_signable(data: bytes) -> int:
    """The page count; ValueError with the reason to show when pyHanko cannot work on the file."""
    try:
        reader = PdfFileReader(io.BytesIO(data), strict=False)
    except Exception as e:  # noqa: BLE001 - any parse failure means the same thing to the person
        raise ValueError('This PDF could not be read. Save or print it again as a PDF and upload that.') from e
    if reader.encrypted:
        raise ValueError('This PDF is password-protected. Upload a copy without a password.')
    n = _page_count(reader)
    if n < 1:
        raise ValueError('This PDF has no pages.')
    return n


# ---------------------------------------------------------------- the audit-trail page

def _pdf_text(s: str) -> str:
    """Latin-1 only (the standard Helvetica font): other characters become '?'. Escaped for a PDF string."""
    s = s.encode('latin-1', 'replace').decode('latin-1')
    return s.replace('\\', '\\\\').replace('(', '\\(').replace(')', '\\)')


def _wrap(text: str, width: int) -> list[str]:
    out, line = [], ''
    words = [w[i:i + width] for w in text.split() for i in range(0, len(w), width)]
    for word in words:
        if line and len(line) + 1 + len(word) > width:
            out.append(line)
            line = word
        else:
            line = f'{line} {word}' if line else word
    return out + ([line] if line else []) or ['']


def _audit_page(writer: IncrementalPdfFileWriter, size: tuple[float, float], trail: dict) -> None:
    w, h = size
    left, y = 48.0, h - 56.0
    ops: list[str] = []

    def line(text: str, *, font='/F1', fs=9.5, gap=13.0, color='0.12 0.14 0.17'):
        nonlocal y
        ops.append(f'BT {color} rg {font} {fs} Tf {left:.1f} {y:.1f} Td ({_pdf_text(text)}) Tj ET')
        y -= gap

    line(f'{trail["org"]} - Certificate of signing', font='/F2', fs=15, gap=22)
    line('Hajiri e-signature audit trail', fs=9, gap=20, color='0.4 0.43 0.47')
    for label, value in (('Document', trail['title']), ('Reference', trail['id']), ('Sent by', trail['sent_by']),
                         ('Sent at', trail['sent_at']), ('Completed at', trail['completed_at']),
                         ('Original SHA-256', trail['original_sha256']), ('Signing certificate', trail['cert'])):
        for i, part in enumerate(_wrap(str(value), 78)):
            line(f'{label}: {part}' if i == 0 else f'    {part}')
    y -= 8
    line('Signers', font='/F2', fs=11.5, gap=17)
    for n, s in enumerate(trail['signers'], 1):
        if y < 120:
            break
        line(f'{n}. {s["name"]}  <{s["email"]}>', font='/F2', fs=10, gap=13)
        for text in (f'Signed {s["signed_at"]} from {s["ip"] or "unknown address"}',
                     f'Viewed {s["viewed_at"] or "-"}; consent: "{s["consent"]}"',
                     f'Approval signature: {s["approval_signature"]}'):
            for part in _wrap(text, 92):
                line('    ' + part, fs=8.5, gap=11.5, color='0.3 0.33 0.37')
        y -= 6
    y = 60.0
    for part in _wrap('Each signer signed while signed in to Hajiri with their own account. The signatures above are '
                      'also embedded in this PDF as digital signatures; any change to the document after signing shows '
                      'in a PDF reader\'s signature panel. Verify the approval signatures with '
                      '"manage.py verify_signatures --public-key".', 110):
        line(part, fs=7.5, gap=10, color='0.45 0.48 0.52')

    stream = generic.StreamObject(stream_data='\n'.join(ops).encode('latin-1'))
    font = lambda base: generic.DictionaryObject({  # noqa: E731
        generic.NameObject('/Type'): generic.NameObject('/Font'),
        generic.NameObject('/Subtype'): generic.NameObject('/Type1'),
        generic.NameObject('/BaseFont'): generic.NameObject(base),
        generic.NameObject('/Encoding'): generic.NameObject('/WinAnsiEncoding'),
    })
    page = generic.DictionaryObject({
        generic.NameObject('/Type'): generic.NameObject('/Page'),
        generic.NameObject('/MediaBox'): generic.ArrayObject([generic.FloatObject(v) for v in (0, 0, w, h)]),
        generic.NameObject('/Resources'): generic.DictionaryObject({
            generic.NameObject('/Font'): generic.DictionaryObject({
                generic.NameObject('/F1'): writer.add_object(font('/Helvetica')),
                generic.NameObject('/F2'): writer.add_object(font('/Helvetica-Bold')),
            }),
        }),
        generic.NameObject('/Contents'): writer.add_object(stream),
    })
    writer.insert_page(page)


# ---------------------------------------------------------------- signing

@dataclass(frozen=True)
class Placement:
    """A signer's box as fractions of the page's visible area, origin top left (what the editor records)."""
    page: int        # 0-based; -1 is the audit-trail page
    x: float
    y: float
    w: float
    h: float
    kind: str = 'signature'   # serializers.KINDS: signature, initials, name, email, date, company, title, text, ...


#: Fields drawn as text; signature and initials are images; a ticked checkbox is a drawn tick; an attachment prints
#: the file's name; a note (instructions to the signer) prints nothing.
TEXT_KINDS = ('name', 'email', 'date', 'company', 'title', 'text', 'number', 'select', 'radio')


@dataclass(frozen=True)
class SignerMark:
    field_name: str
    name: str
    signed_at: datetime
    image_png: bytes | None   # the drawn or typed signature; None draws the name only
    placements: tuple[Placement, ...]
    reason: str
    values: tuple = ()        # what the signer typed, one per placement (None for signature boxes)
    initials_png: bytes | None = None   # the signer's initials, for initials boxes
    email: str | None = None
    pades: bool = True                  # False: filled in only, no digital signature


NPT = timezone(timedelta(hours=5, minutes=45), 'NPT')


def _appearance(image_png: bytes | None, name: str, signed_at: datetime, box: tuple[int, int, int, int]) -> bytes:
    """The visible signature as one PNG the size of the box (at 4x): the signature fitted above a line, the signer's
    name and the time (Nepal time) below it. Drawn here so nothing overlaps whatever the box's shape."""
    from PIL import Image, ImageDraw, ImageFont
    scale = 4
    bw, bh = max(40, (box[2] - box[0]) * scale), max(20, (box[3] - box[1]) * scale)
    canvas = Image.new('RGBA', (bw, bh), (255, 255, 255, 0))
    draw = ImageDraw.Draw(canvas)
    fs = max(10, min(int(bh * 0.13), int(bw * 0.06)))
    font = ImageFont.load_default(fs)
    lines = [f'Signed by {name}', signed_at.astimezone(NPT).strftime('%Y-%m-%d %H:%M NPT')]
    text_h = int(len(lines) * fs * 1.25) + fs // 2
    sig_h = bh - text_h
    if image_png and sig_h > 8:
        img = Image.open(io.BytesIO(image_png)).convert('RGBA')
        bbox = img.getbbox()
        if bbox:
            img = img.crop(bbox)
        img.thumbnail((bw - 8, sig_h - 6), Image.LANCZOS)
        canvas.alpha_composite(img, ((bw - img.width) // 2, max(0, sig_h - img.height - 3)))
    draw.line([(4, sig_h), (bw - 4, sig_h)], fill=(120, 128, 140, 255), width=max(1, scale // 2))
    y = sig_h + fs // 3
    for text in lines:
        draw.text((6, y), text, fill=(40, 46, 56, 255), font=font)
        y += int(fs * 1.25)
    out = io.BytesIO()
    canvas.save(out, 'PNG')
    return out.getvalue()


def _stamp_style(png: bytes) -> StaticStampStyle:
    from PIL import Image
    return StaticStampStyle(background=PdfImage(Image.open(io.BytesIO(png))), border_width=0,
                            background_layout=SimpleBoxLayoutRule(x_align=AxisAlignment.ALIGN_MID,
                                                                  y_align=AxisAlignment.ALIGN_MID,
                                                                  margins=Margins(0, 0, 0, 0)))


def _text_image(text: str, box: tuple[int, int, int, int]) -> bytes:
    """A transparent PNG the size of the box (at 4x) with the text fitted, left aligned and vertically centred."""
    from PIL import Image, ImageDraw, ImageFont
    scale = 4
    bw, bh = max(20, (box[2] - box[0]) * scale), max(10, (box[3] - box[1]) * scale)
    canvas = Image.new('RGBA', (bw, bh), (255, 255, 255, 0))
    draw = ImageDraw.Draw(canvas)
    fs = max(8, int(bh * 0.62))
    font = ImageFont.load_default(fs)
    while fs > 8 and draw.textlength(text, font=font) > bw - 8:
        fs -= 2
        font = ImageFont.load_default(fs)
    top, bottom = draw.textbbox((0, 0), text, font=font)[1::2]
    draw.text((4, (bh - (bottom - top)) // 2 - top), text, fill=(20, 24, 32, 255), font=font)
    out = io.BytesIO()
    canvas.save(out, 'PNG')
    return out.getvalue()


def _stamp_text(writer, page: int, place: Placement, text: str, page_box: tuple[float, float] | None) -> None:
    """Draw `text` into the box on the page as page content (StaticContentStamp)."""
    from PIL import Image
    from pyhanko.pdf_utils.layout import BoxConstraints
    from pyhanko.stamp import StaticContentStamp
    if page_box is not None:          # the audit page this update adds: its box is the size it was made with
        x0, y0, (w, h) = 0.0, 0.0, page_box
    else:
        x0, y0, w, h = _box(None, writer, page)
    left = x0 + place.x * w
    top = y0 + h - place.y * h
    bw, bh = max(8, int(place.w * w)), max(6, int(place.h * h))
    rect = (int(left), int(top - bh), int(left) + bw, int(top))
    style = StaticStampStyle(background=PdfImage(Image.open(io.BytesIO(_text_image(text, rect)))), border_width=0,
                             background_layout=SimpleBoxLayoutRule(x_align=AxisAlignment.ALIGN_MIN,
                                                                   y_align=AxisAlignment.ALIGN_MID,
                                                                   margins=Margins(0, 0, 0, 0)))
    StaticContentStamp(writer, style, BoxConstraints(width=bw, height=bh)).apply(page, rect[0], rect[1])


def _fit_image(png: bytes, box: tuple[int, int, int, int]) -> bytes:
    """A transparent PNG the size of the box (at 4x) with the image trimmed and fitted in the middle."""
    from PIL import Image
    scale = 4
    bw, bh = max(20, (box[2] - box[0]) * scale), max(10, (box[3] - box[1]) * scale)
    canvas = Image.new('RGBA', (bw, bh), (255, 255, 255, 0))
    img = Image.open(io.BytesIO(png)).convert('RGBA')
    bbox = img.getbbox()
    if bbox:
        img = img.crop(bbox)
    img.thumbnail((bw - 8, bh - 8), Image.LANCZOS)
    canvas.alpha_composite(img, ((bw - img.width) // 2, (bh - img.height) // 2))
    out = io.BytesIO()
    canvas.save(out, 'PNG')
    return out.getvalue()


def _tick_image(box: tuple[int, int, int, int]) -> bytes:
    """A ticked checkbox the size of the box (at 4x): a square with a tick, drawn (no font needed)."""
    from PIL import Image, ImageDraw
    scale = 4
    bw, bh = max(12, (box[2] - box[0]) * scale), max(12, (box[3] - box[1]) * scale)
    canvas = Image.new('RGBA', (bw, bh), (255, 255, 255, 0))
    d = ImageDraw.Draw(canvas)
    side = min(bw, bh) - 4
    x0, y0 = (bw - side) // 2, (bh - side) // 2
    lw = max(2, side // 10)
    d.rectangle([x0, y0, x0 + side, y0 + side], outline=(40, 46, 56, 255), width=max(1, lw // 2))
    d.line([(x0 + side * 0.2, y0 + side * 0.55), (x0 + side * 0.42, y0 + side * 0.78), (x0 + side * 0.82, y0 + side * 0.25)],
           fill=(20, 24, 32, 255), width=lw, joint='curve')
    out = io.BytesIO()
    canvas.save(out, 'PNG')
    return out.getvalue()


def _stamp_png(writer, page: int, place: Placement, make, page_box: tuple[float, float] | None) -> None:
    """Draw the PNG `make(rect)` returns into the box on the page as page content."""
    from PIL import Image
    from pyhanko.pdf_utils.layout import BoxConstraints
    from pyhanko.stamp import StaticContentStamp
    if page_box is not None:
        x0, y0, (w, h) = 0.0, 0.0, page_box
    else:
        x0, y0, w, h = _box(None, writer, page)
    left = x0 + place.x * w
    top = y0 + h - place.y * h
    bw, bh = max(6, int(place.w * w)), max(6, int(place.h * h))
    rect = (int(left), int(top - bh), int(left) + bw, int(top))
    style = StaticStampStyle(background=PdfImage(Image.open(io.BytesIO(make(rect)))), border_width=0,
                             background_layout=SimpleBoxLayoutRule(x_align=AxisAlignment.ALIGN_MID,
                                                                   y_align=AxisAlignment.ALIGN_MID,
                                                                   margins=Margins(0, 0, 0, 0)))
    StaticContentStamp(writer, style, BoxConstraints(width=bw, height=bh)).apply(page, rect[0], rect[1])


def _rect(reader: PdfFileReader, page: int, p: Placement) -> tuple[int, int, int, int]:
    x0, y0, w, h = _box(None, reader, page)
    left = x0 + max(0.0, min(p.x, 1.0)) * w
    top = y0 + h - max(0.0, min(p.y, 1.0)) * h
    right = left + max(0.02, min(p.w, 1.0)) * w
    bottom = top - max(0.02, min(p.h, 1.0)) * h
    return int(left), int(bottom), int(right), int(top)


def print_fields(original: bytes, items: list[dict]) -> bytes:
    """HR's own fields printed into the document as page content (one incremental update): text, dates, names, ticks
    and pictures (PNG or JPEG data URLs)."""
    import base64
    w = IncrementalPdfFileWriter(io.BytesIO(original), strict=False)
    reader = PdfFileReader(io.BytesIO(original), strict=False)
    last = _page_count(reader) - 1
    for it in items:
        place = Placement(min(it['page'], last), it['x'], it['y'], it['w'], it['h'], it['kind'])
        v = it.get('value') or ''
        if it['kind'] == 'image' and v.startswith('data:image/'):
            png = base64.b64decode(v.split(',', 1)[1])
            _stamp_png(w, place.page, place, lambda rect, png=png: _fit_image(png, rect), None)
        elif it['kind'] == 'checkbox':
            if v == 'true':
                _stamp_png(w, place.page, place, _tick_image, None)
        elif v:
            _stamp_text(w, place.page, place, v, None)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def build_signed_pdf(original: bytes, trail: dict, marks: list[SignerMark]) -> bytes:
    """The completed document (module docstring). `trail` fills the audit page; `marks` are in signing order."""
    identity = signing_identity()
    trail = {**trail, 'org': ORG_NAME, 'cert': f'{identity.cert.subject.rfc4514_string()} '
                                               f'(SHA-256 {identity.fingerprint[:32]}...)'}
    reader = PdfFileReader(io.BytesIO(original), strict=False)
    last = _page_count(reader) - 1
    size = _box(None, reader, last)[2:]

    w = IncrementalPdfFileWriter(io.BytesIO(original), strict=False)
    _audit_page(w, size, trail)
    audit_index = last + 1
    # Everything except each signer's first signature box becomes page content, in the same update as the audit
    # page and before anyone's digital signature: typed fields, ticks, initials and any further signature boxes.
    for mark in marks:
        first_sig = next((i for i, p in enumerate(mark.placements) if p.kind == 'signature'), None)
        for i, place in enumerate(mark.placements):
            page = audit_index if place.page < 0 or place.page > last else place.page
            pbox = size if page == audit_index else None
            typed = mark.values[i] if i < len(mark.values) else None
            if place.kind in TEXT_KINDS:
                if typed is None and place.kind == 'name':
                    typed = mark.name
                if typed is None and place.kind == 'email':
                    typed = mark.email
                if typed is None and place.kind == 'date':
                    typed = mark.signed_at.astimezone(NPT).strftime('%d %b %Y')
                if typed:
                    _stamp_text(w, page, place, typed, page_box=pbox)
            elif place.kind == 'checkbox':
                if typed:
                    _stamp_png(w, page, place, _tick_image, pbox)
            elif place.kind == 'attachment':
                if isinstance(typed, dict) and typed.get('name'):
                    _stamp_text(w, page, place, f"Attached: {typed['name']}", page_box=pbox)
            elif place.kind == 'initials':
                png = mark.initials_png
                if png:
                    _stamp_png(w, page, place, lambda rect, png=png: _fit_image(png, rect), pbox)
            elif place.kind == 'signature' and i != first_sig:
                _stamp_png(w, page, place, lambda rect, m=mark: _appearance(m.image_png, m.name, m.signed_at, rect), pbox)
    buf = io.BytesIO()
    w.write(buf)
    data = buf.getvalue()

    signer = _pyhanko_signer(identity)
    for mark in [m for m in marks if m.pades]:
        # One digital signature per signer, shown at their first signature box (the others are drawn above).
        boxes = [p for p in mark.placements if p.kind == 'signature'][:1] or [Placement(-1, 0.55, 0.80, 0.36, 0.08)]
        for i, place in enumerate(boxes):
            reader = PdfFileReader(io.BytesIO(data), strict=False)
            page = audit_index if place.page < 0 or place.page > last else place.page
            name = mark.field_name if i == 0 else f'{mark.field_name}.{i + 1}'
            meta = signers.PdfSignatureMetadata(field_name=name, reason=mark.reason, location=ORG_NAME,
                                                name=mark.name, md_algorithm='sha256')
            box = _rect(reader, page, place)
            style = _stamp_style(_appearance(mark.image_png, mark.name, mark.signed_at, box))
            pdf_signer = signers.PdfSigner(meta, signer=signer, stamp_style=style,
                                           new_field_spec=fields.SigFieldSpec(name, on_page=page, box=box))
            out = io.BytesIO()
            pdf_signer.sign_pdf(IncrementalPdfFileWriter(io.BytesIO(data), strict=False), output=out)
            data = out.getvalue()
    return data


def signature_report(data: bytes) -> list[dict]:
    """Each embedded signature: field, signer name, whether the bytes it covers are intact, and whether the file was
    changed after it in ways a signer could not have allowed. Trust in the certificate is not judged here."""
    from pyhanko.sign.validation import validate_pdf_signature
    from pyhanko_certvalidator import ValidationContext
    import logging
    reader = PdfFileReader(io.BytesIO(data), strict=False)
    vc = ValidationContext(trust_roots=[], allow_fetching=False)
    out = []
    quiet = logging.getLogger('pyhanko')     # it logs a traceback for every untrusted (self-signed) certificate
    level, quiet.level = quiet.level, logging.CRITICAL
    try:
        statuses = [(emb, validate_pdf_signature(emb, vc, skip_diff=False)) for emb in reader.embedded_signatures]
    finally:
        quiet.setLevel(level)
    for emb, st in statuses:
        out.append({'field': emb.field_name, 'intact': bool(st.intact and st.valid),
                    'coverage': st.coverage.name if st.coverage else None,
                    'modification': st.modification_level.name if st.modification_level else None})
    return out
