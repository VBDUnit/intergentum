# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подготовка сохранённой веб-страницы к статическому показу в GUI."""
import base64
import re
from email import policy
from email.message import EmailMessage
from email.parser import BytesHeaderParser, BytesParser
from html import escape
from html.parser import HTMLParser
from urllib.parse import unquote, unquote_to_bytes, urljoin, urlsplit

from .html_to_md._encoding import detect_and_decode
from .html_to_md._srcset import _parse_srcset_entries

HTML_TYPES = ('text/html', 'application/xhtml+xml')
MHTML = 'application/x-mimearchive'
MHTML_EXTENSIONS = ('mht', 'mhtml')
HEADER_BYTES = 8192
MAX_SOURCE = 32 * 1024 * 1024
MAX_RENDERED = 64 * 1024 * 1024
MAX_PART = 8 * 1024 * 1024
MAX_PARTS = 256
IMAGE_TYPES = frozenset(('image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/avif',
                         'image/bmp', 'image/x-icon', 'image/vnd.microsoft.icon', 'image/svg+xml'))
CSS_URL = re.compile(r'''(?<![\w-])url\(\s*(?:"([^"]*)"|'([^']*)'|([^'"()]*?))\s*\)''', re.I)
STYLE_END = re.compile(r'<(?=/style)', re.I)
ARIA_ATTR = re.compile(r'aria-[a-z][a-z-]*')
IMAGE_SLOT = re.compile(rb'\x00([0-9]+)\x00')
CSP = ("default-src 'none'; script-src 'none'; style-src 'unsafe-inline'; img-src data:; "
       "base-uri 'none'; form-action 'none'")

TAGS = frozenset('''
    a abbr address article aside b bdi bdo blockquote br caption center cite code col colgroup
    dd del details dfn div dl dt em figcaption figure font footer h1 h2 h3 h4 h5 h6 header hgroup
    hr i img ins kbd li main mark menu nav ol p pre q rp rt ruby s samp section small span strike
    strong sub summary sup table tbody td tfoot th thead time tr tt u ul var wbr
'''.split())
VOID = frozenset(('br', 'col', 'hr', 'img', 'wbr'))
CONTENT_HIDDEN = frozenset(('applet', 'iframe', 'object', 'script', 'select', 'svg', 'template', 'textarea', 'title'))
ATTRS = frozenset('''
    align alt bgcolor border cellpadding cellspacing class color colspan dir face height hidden id
    lang open reversed role rowspan scope size span start title valign width
'''.split())


class Refusal(ValueError):
    """Файл или представление выходит за договор просмотрщика."""


def archive_header(head, extension, hint):
    """Распознать сохранённую страницу среди MIME-сообщений."""
    if b'multipart/related' not in head.lower():
        return False
    headers = BytesHeaderParser(policy=policy.default).parsebytes(head)
    named_archive = (extension or '').casefold() in MHTML_EXTENSIONS or hint == MHTML
    return (headers.get_content_type() == 'multipart/related'
            and (named_archive or bool(headers['Snapshot-Content-Location']))
            and headers.get_param('type', '').casefold() in (*HTML_TYPES, ''))


def _url(base, reference):
    try:
        return urljoin(base, str(reference).strip())
    except ValueError:
        return ''


def _content_id(value):
    return unquote(str(value or '').strip().strip('<>'))


def _part_bytes(part):
    # Проверяем до декодирования. MIME-обёртка base64 может быть крупнее
    # содержимого, но она ограничена общим пределом исходного архива.
    raw = part.get_payload()
    if not isinstance(raw, str):
        raise Refusal('broken')
    encoding = str(part.get('Content-Transfer-Encoding', '')).strip().lower()
    ceiling = MAX_SOURCE if encoding in ('base64', 'quoted-printable') else MAX_PART
    if len(raw) > ceiling:
        raise Refusal('too-large')
    data = part.get_payload(decode=True)
    if data is None or part.defects:
        raise Refusal('broken')
    if len(data) > MAX_PART:
        raise Refusal('too-large')
    return data


class Resources:
    def __init__(self, base='', parts=()):
        self.base = base
        self.parts = {}
        self.decoded = {}
        self.data_urls = {}
        self.remaining = MAX_SOURCE
        for part in parts:
            location = part['Content-Location']
            cid = _content_id(part['Content-ID'])
            if location:
                self.parts.setdefault(_url(base, location), part)
            if cid:
                self.parts.setdefault('cid:' + cid, part)

    def lookup(self, reference, base):
        if reference[:4].casefold() == 'cid:':
            return self.parts.get('cid:' + _content_id(reference[4:]))
        return self.parts.get(_url(base, reference)) or self.parts.get(_url(self.base, reference))

    def read(self, part):
        if part not in self.decoded:
            data = _part_bytes(part)
            self.remaining -= len(data)
            if self.remaining < 0:
                raise Refusal('too-large')
            self.decoded[part] = data
        return self.decoded[part]

    def image(self, reference, base):
        reference = reference.strip()
        header, comma, data = reference.partition(',')
        if comma and header[:5].casefold() == 'data:':
            kind = header[5:].split(';', 1)[0].casefold()
            if kind in IMAGE_TYPES and len(data) <= MAX_PART:
                # Только канонический base64 попадает в URL, в том числе из обычного HTML.
                try:
                    raw = (base64.b64decode(data, validate=True) if header.lower().endswith(';base64')
                           else unquote_to_bytes(data))
                except ValueError:
                    return ''
                if raw:
                    return f'data:{kind};base64,' + base64.b64encode(raw).decode('ascii')
            return ''
        part = self.lookup(reference, base)
        if part is None or part.get_content_type() not in IMAGE_TYPES:
            return ''
        if part not in self.data_urls:
            data = self.read(part)
            self.data_urls[part] = f'data:{part.get_content_type()};base64,' + base64.b64encode(data).decode('ascii')
        return self.data_urls[part]

    def stylesheet(self, reference, base):
        part = self.lookup(reference, base)
        if part is None or part.get_content_type() != 'text/css':
            return '', base
        location = part['Content-Location']
        return _decode(self.read(part), part.get_content_charset()), _url(self.base, location) if location else base


def _relative_asset(reference):
    """Путь из URL сохранённой страницы. Query и fragment не входят в имя файла."""
    reference = reference.strip()
    if not reference or any(char in reference for char in '\\\r\n\t\x00'):
        return ''
    try:
        url = urlsplit(reference)
        path = unquote(url.path, errors='strict')
    except ValueError:
        return ''
    if url.scheme or url.netloc or path.startswith('/') or any(char in path for char in '\\:\r\n\t\x00'):
        return ''
    parts = path.split('/')
    if '..' in parts or '{{' in path or len(path) > 1024:
        return ''
    return '/'.join(part for part in parts if part and part != '.')


class ImageReferences(Resources):
    def __init__(self):
        super().__init__()
        self.names = {}

    def image(self, reference, base):
        name = _relative_asset(reference)
        if name and len(self.names) < MAX_PARTS:
            self.names[name] = None
        return ''


class LocalImageSlots(Resources):
    def __init__(self, names):
        super().__init__()
        self.slots = {name: f'\x00{index}\x00' for index, name in enumerate(names)}

    def image(self, reference, base):
        return self.slots.get(_relative_asset(reference)) or super().image(reference, base)


def inline_images(template, images, limit):
    """Заполнить слоты после проверки точного размера, включая повторные ссылки на картинки."""
    prefixes = [f'data:{kind};base64,'.encode('ascii') for kind, _data in images]
    sizes = [len(prefix) + 4 * ((len(data) + 2) // 3) for prefix, (_kind, data) in zip(prefixes, images)]
    length = len(template)
    for match in IMAGE_SLOT.finditer(template):
        length += sizes[int(match[1])] - len(match[0])
        if length > limit:
            return None

    encoded = {}

    def image(match):
        index = int(match[1])
        if index not in encoded:
            encoded[index] = prefixes[index] + base64.b64encode(images[index][1])
        return encoded[index]

    return IMAGE_SLOT.sub(image, template)


def _decode(data, charset=None):
    return detect_and_decode(data, charset, repair_double_encoded=False).text


def _archive(data):
    remaining = MAX_PARTS

    def new_part(**kwargs):
        nonlocal remaining
        if remaining == 0:
            raise Refusal('too-large')
        remaining -= 1
        return EmailMessage(**kwargs)

    message = BytesParser(new_part, policy=policy.default).parsebytes(data)
    if message.get_content_type() != 'multipart/related' or message.defects:
        raise Refusal('broken')
    children = message.get_payload()
    if not isinstance(children, list) or not children:
        raise Refusal('broken')
    start = _content_id(message.get_param('start'))
    root = next((part for part in children if _content_id(part['Content-ID']) == start), None) if start else children[0]
    if root is not None and root.get_content_type() == 'multipart/alternative':
        root = next((part for part in root.iter_parts() if part.get_content_type() in HTML_TYPES), None)
    if root is None or root.get_content_type() not in HTML_TYPES:
        raise Refusal('broken')
    snapshot_url = str(message['Snapshot-Content-Location'] or message['Content-Location'] or '')
    base = _url(snapshot_url, root['Content-Location']) if root['Content-Location'] else snapshot_url
    assets = Resources(base, (part for part in message.walk() if not part.is_multipart() and part is not root))
    return _decode(assets.read(root), root.get_content_charset()), assets


class Preview(HTMLParser):
    """Сохраняет структуру и стили, оставляя только пассивные элементы."""

    def __init__(self, assets, limit):
        super().__init__(convert_charrefs=True)
        self.assets = assets
        self.base = assets.base
        self.remaining = limit
        self.body = []
        self.styles = []
        self.html_attrs = self.body_attrs = ''
        self.hidden = []
        self.in_head = False
        self.in_style = False
        self.has_base = False

    def _append(self, target, value):
        self.remaining -= len(value.encode('utf-8'))
        if self.remaining < 0:
            raise Refusal('render-limit')
        target.append(value)

    def _css(self, value, base):
        # Если экранированный CSS-адрес не обработан здесь, внешние загрузки
        # всё равно блокирует CSP документа.
        remaining = self.remaining - len(value.encode('utf-8'))

        def substitute(match):
            nonlocal remaining
            ref = next(text for text in match.groups() if text is not None)
            image = self.assets.image(ref, base)
            replacement = f'url("{image}")' if image else 'none'
            remaining += len(match[0].encode('utf-8')) - len(replacement)
            if remaining < 0:
                raise Refusal('render-limit')
            return replacement

        return STYLE_END.sub(lambda _match: r'\3c ', CSS_URL.sub(substitute, value))

    def _attrs(self, attrs, tag):
        values = {key: value or '' for key, value in reversed(attrs)}
        attributes = {key: value for key, value in values.items() if key in ATTRS or ARIA_ATTR.fullmatch(key)}
        if 'style' in values:
            attributes['style'] = self._css(values['style'], self.base)
        if tag == 'img':
            source = self.assets.image(values.get('src', ''), self.base)
            for url, _width, _density in _parse_srcset_entries(values.get('srcset', '')):
                if source:
                    break
                source = self.assets.image(url, self.base)
            if source:
                attributes['src'] = source
        return ''.join(f' {key}="{escape(value, quote=True)}"' for key, value in attributes.items())

    def handle_starttag(self, tag, attrs):
        if self.hidden:
            if tag == self.hidden[-1]:
                self.hidden.append(tag)
            return
        if tag in CONTENT_HIDDEN:
            self.hidden.append(tag)
        elif tag == 'html':
            self.html_attrs = self._attrs(attrs, tag)
        elif tag == 'head':
            self.in_head = True
        elif tag == 'body':
            self.in_head = False
            self.body_attrs = self._attrs(attrs, tag)
        elif tag == 'style':
            self.in_style = True
        elif tag == 'base' and not self.has_base:
            href = dict(attrs).get('href')
            if href:
                self.base = _url(self.base, href)
                self.has_base = True
        elif tag == 'link':
            props = dict(attrs)
            if 'stylesheet' in (props.get('rel') or '').lower().split():
                value, base = self.assets.stylesheet(props.get('href') or '', self.base)
                self._style(value, base)
        elif tag in TAGS:
            self.in_head = False
            self._append(self.body, f'<{tag}{self._attrs(attrs, tag)}>')

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.hidden:
            if self.hidden[-1] == tag:
                self.hidden.pop()
        elif tag == 'style':
            self.in_style = False
        elif tag == 'head':
            self.in_head = False
        elif tag in TAGS and tag not in VOID:
            self._append(self.body, f'</{tag}>')

    def _style(self, value, base):
        if value:
            self._append(self.styles, '<style>' + self._css(value, base) + '</style>')

    def handle_data(self, data):
        if self.hidden:
            return
        if self.in_style:
            self._style(data, self.base)
        elif not self.in_head:
            self._append(self.body, escape(data, quote=False))

    def document(self):
        return (f'<!doctype html><html{self.html_attrs}><head><meta charset="utf-8">'
                f'<meta http-equiv="Content-Security-Policy" content="{CSP}">'
                + ''.join(self.styles) + f'</head><body{self.body_attrs}>' + ''.join(self.body) + '</body></html>')


def _parse(source, assets, limit):
    parser = Preview(assets, limit)
    parser.feed(source)
    parser.close()
    return parser


def image_references(data, charset):
    assets = ImageReferences()
    try:
        _parse(_decode(data, charset), assets, MAX_RENDERED)
    except Refusal as error:
        return {'error': str(error), 'names': []}
    except (RecursionError, ValueError):
        return {'error': 'broken', 'names': []}
    return {'error': '', 'names': list(assets.names)}


def prepare(data, archive, charset, limit, names=()):
    try:
        # Декодер убирает NUL из исходника. Такие байты в шаблоне появляются только на местах наших картинок.
        source, assets = _archive(data) if archive else (_decode(data, charset), LocalImageSlots(names))
        parser = _parse(source, assets, limit)
        rendered = parser.document().encode('utf-8')
        if len(rendered) > limit:
            raise Refusal('render-limit')
    except Refusal as error:
        return {'error': str(error), 'data': b''}
    except (RecursionError, ValueError):
        return {'error': 'broken', 'data': b''}
    return {'error': None, 'data': rendered}
