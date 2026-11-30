"""
A letter as an A4 PDF ready for e-signing.

The letter text is the same format as printed letters (hajiri.documents.letters: blank lines between paragraphs,
"- " bullets, **bold**, {{placeholders}}). Places to sign ({{sign.employee}}, {{initials.employee}},
{{date.employee}}, {{sign.company}}, {{date.company}}) become empty boxes on the page; their positions come back as
fractions of the page (origin top left, the e-signature placements format), so the signing fields sit exactly on them.

When the text has no place for someone to sign, a block is added at the end: "For <company>" with the signatory's
box (when a signatory signs) and "Accepted by" with the employee's signature and date.

Pure: text and values in, (PDF bytes, places) out. Every value is escaped, so nothing in a name or an edited letter
can add markup.
"""
from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Flowable, Image, KeepTogether, ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer, Table

from .letters import SIGN_KEYS, TOKEN

PAGE_W, PAGE_H = A4
INK = colors.HexColor('#17191e')
MUTED = colors.HexColor('#4b505a')
RULE = colors.HexColor('#12773a')

#: Size of each kind of place on the page, in points.
SIZES = {'signature': (190, 46), 'initials': (64, 30), 'date': (120, 18)}

_body = ParagraphStyle('body', fontName='Helvetica', fontSize=10.5, leading=15.5, textColor=INK, alignment=TA_JUSTIFY,
                       spaceAfter=8)
_subject = ParagraphStyle('subject', parent=_body, fontName='Helvetica-Bold', fontSize=12, alignment=TA_CENTER,
                          spaceBefore=4, spaceAfter=14)
_small = ParagraphStyle('small', parent=_body, fontSize=8.5, leading=11, textColor=MUTED, alignment=TA_RIGHT, spaceAfter=0)
_label = ParagraphStyle('label', parent=_body, fontSize=8.5, leading=11, textColor=MUTED, alignment=0, spaceAfter=0)


@dataclass
class Place:
    who: str        # 'employee' or 'company'
    kind: str       # 'signature', 'initials' or 'date'
    page: int = 0   # 0-based
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0


class SignBox(Flowable):
    """An empty place to sign: a faint baseline with a small caption under it. Where it lands on the page is recorded
    on its Place when it is drawn."""

    def __init__(self, place: Place, caption: str):
        super().__init__()
        self.place = place
        self.caption = caption
        self.bw, self.bh = SIZES[place.kind]

    def wrap(self, avail_w, avail_h):
        return self.bw, self.bh + 12

    def draw(self):
        c = self.canv
        c.saveState()
        c.setStrokeColor(colors.HexColor('#9aa2ad'))
        c.setLineWidth(0.6)
        c.line(0, 12, self.bw, 12)
        c.setFont('Helvetica', 7.5)
        c.setFillColor(MUTED)
        c.drawString(0, 3, self.caption)
        c.restoreState()
        ax, ay = c.absolutePosition(0, 12)              # the box sits on the baseline
        p = self.place
        p.page = c.getPageNumber() - 1
        p.x, p.w = ax / PAGE_W, self.bw / PAGE_W
        p.y, p.h = 1 - (ay + self.bh) / PAGE_H, self.bh / PAGE_H


def _inline(text: str, values: dict, missing: dict) -> str:
    """One line of letter text as ReportLab markup: values filled in and escaped, **bold** kept."""
    out, last = [], 0
    for m in TOKEN.finditer(text):
        out.append(escape(text[last:m.start()]))
        v = values.get(m[1])
        if v in (None, ''):
            missing[m[1]] = None
        else:
            out.append(escape(str(v)).replace('*', '&#42;'))
        last = m.end()
    out.append(escape(text[last:]))
    joined = re.sub(r'\*\*\s*\*\*', '', ''.join(out))          # a bold detail that was blank
    return re.sub(r'\*\*([^*\n]+)\*\*', r'<b>\1</b>', joined)


CAPTION = {('employee', 'signature'): 'Signature: {e}', ('employee', 'initials'): 'Initials',
           ('employee', 'date'): 'Date', ('company', 'signature'): 'For {c}', ('company', 'date'): 'Date'}


def _line(line: str, values: dict, missing: dict, places: list[Place], names: dict) -> list:
    """A line of text; places to sign in it become boxes (text before and after stays as paragraphs)."""
    parts, last, out = [], 0, []
    for m in TOKEN.finditer(line):
        if m[1] in SIGN_KEYS:
            parts.append(('text', line[last:m.start()]))
            parts.append(('sign', m[1]))
            last = m.end()
    parts.append(('text', line[last:]))
    for kind, val in parts:
        if kind == 'text':
            if val.strip():
                out.append(Paragraph(_inline(val, values, missing), _body))
        else:
            what, who = val.split('.')
            place = Place(who=who, kind='signature' if what == 'sign' else what)
            places.append(place)
            out.append(SignBox(place, CAPTION[(who, place.kind)].format(e=names['employee'], c=names['company'])))
    return out


def _blocks(body: str, values: dict, missing: dict, places: list[Place], names: dict) -> list:
    flow = []
    text = re.sub(r'\r\n?', '\n', body)
    for block in [b.strip() for b in re.split(r'\n\s*\n', text) if b.strip()]:
        items = []
        for ln in block.split('\n'):
            m = re.match(r'^\s*[-•]\s+(.*)$', ln)
            if m:
                items.append(m[1])
                continue
            if items:
                flow.append(_bullets(items, values, missing))
                items = []
            flow.extend(_line(ln, values, missing, places, names))
        if items:
            flow.append(_bullets(items, values, missing))
        flow.append(Spacer(1, 4))
    return flow


def _bullets(items, values, missing):
    return ListFlowable([ListItem(Paragraph(_inline(i, values, missing), _body), leftIndent=12) for i in items],
                        bulletType='bullet', start='•', leftIndent=12, bulletFontSize=8)


def _logo(data_url: str | None):
    m = re.match(r'^data:image/(png|jpeg);base64,([A-Za-z0-9+/=]+)$', data_url or '')
    if not m:
        return None
    try:
        img = Image(io.BytesIO(base64.b64decode(m[2])))
        ratio = img.imageWidth / max(1, img.imageHeight)
        img.drawHeight, img.drawWidth = 30, 30 * ratio
        return img
    except Exception:  # noqa: BLE001 - a broken logo only drops the logo
        return None


def build_letter_pdf(*, company: dict, ref_no: str, date_label: str, subject: str, body: str, values: dict,
                     signatory: dict, company_signs: bool) -> tuple[bytes, list[Place], list[str]]:
    """The letter as PDF bytes, its places to sign (with positions) and the placeholders that had no value."""
    missing: dict[str, None] = {}
    places: list[Place] = []
    names = {'employee': values.get('employee.name') or 'Employee', 'company': company.get('name') or 'the company'}
    head_right = Paragraph('<b>%s</b><br/>%s%s' % (
        escape(company.get('name') or ''), escape(company.get('address') or ''),
        f"<br/>PAN {escape(company['pan'])}" if company.get('pan') else ''), _small)
    head = Table([[_logo(company.get('logoDataUrl')) or '', head_right]], colWidths=[PAGE_W * 0.35, None])
    head.setStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LINEBELOW', (0, 0), (-1, 0), 1.4, RULE),
                   ('BOTTOMPADDING', (0, 0), (-1, -1), 8), ('LEFTPADDING', (0, 0), (-1, -1), 0),
                   ('RIGHTPADDING', (0, 0), (-1, -1), 0)])
    meta = Table([[Paragraph(f'Ref: <b>{escape(ref_no)}</b>', _label),
                   Paragraph(f'Date: <b>{escape(date_label)}</b>', _small)]], colWidths=[None, None])
    meta.setStyle([('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 0),
                   ('TOPPADDING', (0, 0), (-1, -1), 10)])
    flow = [head, meta, Spacer(1, 6), Paragraph(f'<u>{_inline(subject, values, missing)}</u>', _subject)]
    flow += _blocks(body, values, missing, places, names)

    has = {(p.who, p.kind) for p in places}
    # Closing blocks for whoever has no place to sign in the text.
    if ('company', 'signature') not in has:
        closing = [Spacer(1, 10), Paragraph('Yours sincerely,', _body)]
        if company_signs:
            p = Place(who='company', kind='signature')
            places.append(p)
            closing.append(SignBox(p, f"For {names['company']}"))
        else:
            closing.append(Spacer(1, 28))
        closing.append(Paragraph('<b>%s</b><br/>%s' % (escape(signatory.get('name') or ''),
                                                      escape(signatory.get('title') or '')), _body))
        flow.append(KeepTogether(closing))
    if ('employee', 'signature') not in has:
        sig, date = Place(who='employee', kind='signature'), Place(who='employee', kind='date')
        places += [sig, date]
        flow.append(KeepTogether([
            Spacer(1, 14), Paragraph('<b>Accepted by the employee</b>', _body),
            Paragraph('I have read and accept the terms of this letter.', _body),
            SignBox(sig, f"Signature: {names['employee']}"), Spacer(1, 4), SignBox(date, 'Date')]))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont('Helvetica', 7.5)
        canvas.setFillColor(colors.HexColor('#8a8f99'))
        canvas.drawString(20 * mm, 12 * mm, f"Reference {ref_no}. Issued from Hajiri by {names['company'].rstrip('.')}.")
        canvas.drawRightString(PAGE_W - 20 * mm, 12 * mm, f'Page {doc.page}')
        canvas.restoreState()

    out = io.BytesIO()
    doc = SimpleDocTemplate(out, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm,
                            bottomMargin=22 * mm, title=subject, author=names['company'])
    doc.build(flow, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue(), places, [k for k in missing if k not in SIGN_KEYS]
