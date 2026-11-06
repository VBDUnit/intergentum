# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""HTML по первым байтам (ТЗ починки `fetch` 06.11) — правило браузеров (WHATWG MIME Sniffing §7.1, «HTML»): после
BOM, пробелов, комментариев `<!-- … -->` и объявления `<?xml … ?>` в первом килобайте стоит `<!doctype html` или
`<html` (регистр не важен), за которым пробел или `>`. Пробы на `<head`/`<body`/`<script` нет: на XML и шаблонах они
дают ложные срабатывания. Одна реализация на анализатор распознавания и утверждение."""

HTML = 'text/html'
EXTENSIONS = ('html', 'htm')
#: Сколько байт смотреть: пролог страницы (BOM, комментарии, объявление XML) укладывается с запасом.
HEAD_BYTES = 1024
_BOMS = ((b'\xef\xbb\xbf', 'utf-8'), (b'\xff\xfe', 'utf-16-le'), (b'\xfe\xff', 'utf-16-be'))
_OPENINGS = ('<!doctype html', '<html')
_SPACE = ' \t\n\r\f'
_END = _SPACE + '>'


def _text(head):
    for bom, codec in _BOMS:
        if head.startswith(bom):
            return head[len(bom):].decode(codec, errors='ignore')
    return head.decode('latin-1')


def _skip(text, position, opening, closing):
    end = text.find(closing, position + len(opening))
    return None if end < 0 else end + len(closing)


def is_html(head):
    """Байты начала чанка (не больше `HEAD_BYTES`) — HTML?"""
    text = _text(bytes(head[:HEAD_BYTES]))
    position = 0
    while position is not None and position < len(text):
        while position < len(text) and text[position] in _SPACE:
            position += 1
        if text.startswith('<!--', position):
            position = _skip(text, position, '<!--', '-->')
        elif text.startswith('<?xml', position):
            position = _skip(text, position, '<?xml', '?>')
        else:
            lowered = text[position:position + 16].lower()
            for opening in _OPENINGS:
                after = position + len(opening)
                if lowered.startswith(opening) and after < len(text) and text[after] in _END:
                    return True
            return False
    return False
