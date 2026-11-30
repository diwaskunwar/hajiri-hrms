"""
Letters written in the document editor (formatted text) instead of the older plain-text format.

The editor saves a small subset of HTML: paragraphs, headings (h1-h3), bold, italic, underline, bullet and numbered
lists, line breaks, simple tables, text alignment, and details as <span data-field="employee.name"></span>. This
module parses that subset into a tree, dropping every other tag and attribute, and turns it into:

- safe HTML for printed letters (every value and every piece of text escaped again), and
- ReportLab flowables for the signing PDF.

Plain-text letters (the older format) are told apart by not starting with a tag; hajiri.documents.letters keeps
rendering those.
"""
from __future__ import annotations

import html as _html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

BLOCK = {'p', 'h1', 'h2', 'h3', 'ul', 'ol', 'li', 'table', 'tbody', 'thead', 'tr', 'td', 'th', 'hr'}
INLINE = {'strong', 'b', 'em', 'i', 'u', 'span', 'br'}
ALIGN = {'left', 'center', 'right', 'justify'}
SKIP = {'script', 'style', 'template', 'noscript', 'iframe', 'object', 'svg', 'math', 'title', 'head'}
_KEY = re.compile(r'^[a-z_.]{1,60}$')


def is_html(body: str) -> bool:
    return body.lstrip().startswith('<')


@dataclass
class El:
    tag: str
    align: str | None = None
    key: str | None = None            # data-field
    sign: bool = False                # a table of signature lines (side by side): printed without borders
    children: list = field(default_factory=list)


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = El('root')
        self.stack = [self.root]
        self.skip = 0                     # inside <script>, <style>...: their text is dropped too

    def handle_starttag(self, tag, attrs):
        if tag in SKIP:
            self.skip += 1
            return
        tag = {'b': 'strong', 'i': 'em'}.get(tag, tag)
        if tag not in BLOCK | INLINE:
            return
        a = dict(attrs)
        el = El(tag)
        m = re.search(r'text-align:\s*(\w+)', a.get('style') or '')
        if m and m[1] in ALIGN and tag in ('p', 'h1', 'h2', 'h3', 'td', 'th'):
            el.align = m[1]
        if tag == 'table' and a.get('data-sign'):
            el.sign = True
        if tag == 'span':
            key = a.get('data-field') or ''
            if not _KEY.match(key):
                return                    # an ordinary span: keep its text, drop the tag
            el.key = key
        self.stack[-1].children.append(el)
        if tag not in ('br', 'hr'):                   # a detail's own text (the editor's label) stays inside it, unused
            self.stack.append(el)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in SKIP:
            self.skip = max(0, self.skip - 1)
            return
        tag = {'b': 'strong', 'i': 'em'}.get(tag, tag)
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if not self.skip:
            self.stack[-1].children.append(data)


def parse(body: str) -> El:
    p = _Parser()
    p.feed(body)
    p.close()
    return p.root


def field_keys(body: str) -> list[str]:
    """Every detail key used (in order, once each)."""
    out: dict[str, None] = {}

    def walk(el):
        for c in el.children:
            if isinstance(c, El):
                if c.key:
                    out[c.key] = None
                walk(c)
    walk(parse(body))
    return list(out)


def plain_text(body: str) -> str:
    """The words only (for checks such as "is it empty")."""
    def walk(el):
        return ''.join(c if isinstance(c, str) else (f'[{c.key}]' if c.key else walk(c)) for c in el.children)
    return walk(parse(body))


# ---------------------------------------------------------------- printed letters (HTML)

def to_html(body: str, values: dict, missing: dict, mark: bool = False) -> str:
    """Safe HTML: only the allowed tags, details filled in and escaped; a missing detail is marked (preview) or blank."""
    def value(key):
        v = values.get(key)
        if key == 'company.logo':          # a picture, not text; nothing when the company has no logo
            ok = isinstance(v, str) and re.match(r'^data:image/(png|jpeg|svg\+xml);base64,[A-Za-z0-9+/=]+$', v)
            return f'<img class="logo" src="{_html.escape(v)}" alt="">' if ok else ''
        if v in (None, ''):
            missing[key] = None
            from .letters import LABEL     # the detail's plain name, not its key
            return f'<span class="missing">[{_html.escape(LABEL.get(key, key))}]</span>' if mark else ''
        return _html.escape(str(v))

    def walk(el):
        out = []
        for c in el.children:
            if isinstance(c, str):
                out.append(_html.escape(c))
            elif c.key:
                out.append(value(c.key))
            elif c.tag == 'br':
                out.append('<br>')
            elif c.tag == 'hr':
                out.append('<hr>')
            elif c.tag == 'span':
                out.append(walk(c))
            else:
                style = f' style="text-align:{c.align}"' if c.align else ''
                cls = ' class="sign"' if c.sign else ''
                out.append(f'<{c.tag}{style}{cls}>{walk(c)}</{c.tag}>')
        return ''.join(out)
    return walk(parse(body))


# ---------------------------------------------------------------- signing PDF (ReportLab)

def _inline(el: El, values: dict, missing: dict) -> str:
    """ReportLab paragraph markup for an element's inline content."""
    out = []
    for c in el.children:
        if isinstance(c, str):
            out.append(_html.escape(c, quote=False))
        elif c.key:
            v = values.get(c.key)
            if c.key == 'company.logo':
                continue                  # drawn as a picture by the paragraph (logo_of)
            if v in (None, ''):
                missing[c.key] = None
            else:
                out.append(_html.escape(str(v), quote=False))
        elif c.tag == 'br':
            out.append('<br/>')
        elif c.tag in ('strong', 'em', 'u'):
            t = {'strong': 'b', 'em': 'i', 'u': 'u'}[c.tag]
            inner = _inline(c, values, missing)
            if inner.strip():
                out.append(f'<{t}>{inner}</{t}>')
        else:
            out.append(_inline(c, values, missing))
    return ''.join(out)


def flowables(body: str, values: dict, missing: dict, styles: dict) -> list:
    """The letter body as ReportLab flowables. styles: {'body', 'h1', 'h2', 'h3'} ParagraphStyles."""
    from reportlab.lib.enums import TA_CENTER, TA_JUSTIFY, TA_LEFT, TA_RIGHT
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import ListFlowable, ListItem, Paragraph, Spacer, Table

    AL = {'left': TA_LEFT, 'center': TA_CENTER, 'right': TA_RIGHT, 'justify': TA_JUSTIFY}

    def para(el, base):
        style = base if not el.align else ParagraphStyle(f'{base.name}-{el.align}', parent=base, alignment=AL[el.align])
        if has_logo(el):
            img = logo_image(values.get('company.logo'))
            if img is not None:
                img.hAlign = {'center': 'CENTER', 'right': 'RIGHT'}.get(el.align or '', 'LEFT')
                return img
        text = _inline(el, values, missing)
        return Paragraph(text, style) if text.strip() else Spacer(1, base.leading * 0.6)

    def block(el):
        if el.tag in ('p', 'h1', 'h2', 'h3'):
            return [para(el, styles['body' if el.tag == 'p' else el.tag])]
        if el.tag == 'hr':
            from reportlab.platypus import HRFlowable
            return [HRFlowable(width='100%', thickness=1.4, color='#12773a', spaceBefore=2, spaceAfter=6)]
        if el.tag in ('ul', 'ol'):
            items = []
            for li in (c for c in el.children if isinstance(c, El) and c.tag == 'li'):
                parts = [f for c in li.children if isinstance(c, El) for f in block(c)] or \
                        [Paragraph(_inline(li, values, missing), styles['body'])]
                items.append(ListItem(parts, leftIndent=14))
            if not items:
                return []
            kw = {'bulletType': '1'} if el.tag == 'ol' else {'bulletType': 'bullet', 'start': '•', 'bulletFontSize': 8}
            return [ListFlowable(items, leftIndent=14, **kw)]
        if el.tag in ('table', 'tbody', 'thead'):
            rows = []

            heads = []                    # (column, row) of header cells: bold on a light shade

            def cell(td):
                if td.tag == 'th':
                    return [Paragraph(_inline(td, values, missing), styles.get('th', styles['body']))]
                parts = [f for c in td.children if isinstance(c, El) and c.tag in BLOCK for f in block(c)]
                return parts or [Paragraph(_inline(td, values, missing), styles['body'])]

            def collect(e):
                for c in e.children:
                    if isinstance(c, El) and c.tag == 'tr':
                        cells = [td for td in c.children if isinstance(td, El) and td.tag in ('td', 'th')]
                        heads.extend((i, len(rows)) for i, td in enumerate(cells) if td.tag == 'th')
                        rows.append([cell(td) for td in cells])
                    elif isinstance(c, El) and c.tag in ('tbody', 'thead'):
                        collect(c)
            collect(el)
            rows = [r for r in rows if r]
            if not rows:
                return []
            width = max(len(r) for r in rows)
            rows = [r + [''] * (width - len(r)) for r in rows]
            # Two columns with labels on the left (a terms table): a narrower label column.
            labels = width == 2 and rows and all((0, r) in heads for r in range(len(rows)))
            widths = ['34%', '66%'] if labels else [f'{100 / width:.2f}%'] * width
            t = Table(rows, hAlign='LEFT', colWidths=widths)
            look = [('VALIGN', (0, 0), (-1, -1), 'TOP'), ('TOPPADDING', (0, 0), (-1, -1), 3),
                    ('BOTTOMPADDING', (0, 0), (-1, -1), 3)]
            if el.sign:                   # signature lines side by side: no borders, a little room between columns
                look += [('LEFTPADDING', (0, 0), (-1, -1), 0), ('RIGHTPADDING', (0, 0), (-1, -1), 18)]
            else:
                look.append(('GRID', (0, 0), (-1, -1), 0.5, '#9aa2ad'))
                look += [('BACKGROUND', h, h, '#f1f3f5') for h in heads]
            t.setStyle(look)
            return [Spacer(1, 6), t, Spacer(1, 6)] if el.sign else [t, Spacer(1, 6)]
        # Loose inline content at the top level becomes a paragraph.
        text = _inline(El('p', children=[el]), values, missing)
        return [Paragraph(text, styles['body'])] if text.strip() else []

    out = []
    root = parse(body)
    loose = []
    for c in root.children:
        if isinstance(c, El) and c.tag in BLOCK:
            if loose:
                out += block(El('p', children=loose))
                loose = []
            out += block(c)
        elif not (isinstance(c, str) and not c.strip()):
            loose.append(c)
    if loose:
        out += block(El('p', children=loose))
    return out


def has_logo(el: El) -> bool:
    return any(isinstance(c, El) and (c.key == 'company.logo' or has_logo(c)) for c in el.children)


def logo_image(data_url):
    """The company logo (PNG or JPEG data URL) as a ReportLab image about 34pt high, or None."""
    import base64
    import io
    m = re.match(r'^data:image/(png|jpeg);base64,([A-Za-z0-9+/=]+)$', data_url or '')
    if not m:
        return None
    try:
        from reportlab.platypus import Image
        img = Image(io.BytesIO(base64.b64decode(m[2])))
        ratio = img.imageWidth / max(1, img.imageHeight)
        img.drawHeight, img.drawWidth = 34, 34 * ratio
        return img
    except Exception:  # noqa: BLE001 - a broken logo only drops the logo
        return None
