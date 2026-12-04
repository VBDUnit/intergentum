# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""HTML по первым байтам. Для файлов с HTML-расширением допускаются длинный пролог
и опущенный тег html. Расширение само по себе тип не подтверждает."""
import re

HTML = 'text/html'
EXTENSIONS = ('html', 'htm', 'xhtml')
HEAD_BYTES = 1024
FILE_HEAD_BYTES = 4096
_BOMS = ((b'\xef\xbb\xbf', 'utf-8'), (b'\xff\xfe', 'utf-16-le'), (b'\xfe\xff', 'utf-16-be'))
_SPACE = ' \t\n\r\f'
_PAGE_OPEN = re.compile(r'(?:<!doctype[ \t\n\r\f]+html|<html)(?=[ \t\n\r\f>])', re.I | re.ASCII)
_FILE_OPEN = re.compile(r'<(?:head|body|meta|title)(?=[ \t\n\r\f>/])', re.I | re.ASCII)


def head_bytes(extension):
    return FILE_HEAD_BYTES if (extension or '').casefold() in EXTENSIONS else HEAD_BYTES


def _text(head):
    for bom, codec in _BOMS:
        if head.startswith(bom):
            return head[len(bom):].decode(codec, errors='ignore')
    return head.decode('latin-1')


def _skip(text, position, opening, closing):
    end = text.find(closing, position + len(opening))
    return None if end < 0 else end + len(closing)


def is_html(head, extension=None):
    """Распознать начало веб-страницы после BOM, комментариев и пролога."""
    limit = head_bytes(extension)
    text = _text(bytes(head[:limit]))
    position = 0
    while position is not None and position < len(text):
        while position < len(text) and text[position] in _SPACE:
            position += 1
        if text.startswith('<!--', position):
            position = _skip(text, position, '<!--', '-->')
        elif text.startswith('<?xml', position):
            position = _skip(text, position, '<?xml', '?>')
        else:
            return bool(_PAGE_OPEN.match(text, position)
                        or limit == FILE_HEAD_BYTES and _FILE_OPEN.match(text, position))
    return False
