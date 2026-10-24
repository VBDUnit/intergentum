# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Текст файлов по канону кодировок (арх §7, v26.14): байты → текст с кодировкой, BOM и стилем переводов строк, и
обратно — запись в кодировке файла с его переводами строк и BOM; новые файлы — `[encoding].write_new` /
`newline_new`.

Чистые функции над байтами: файлы читают и пишут тулы актами. Кодировку распознаёт ядро
(`kernel_detect_text_encoding_non_atomic`); «бинарный ли файл» ядро не отвечает — здесь эвристика по шапке."""
import codecs
import dataclasses

from modules.files import state

LF, CRLF, CR, MIXED, NONE = 'lf', 'crlf', 'cr', 'mixed', 'none'
NEWLINE_TEXT = {LF: '\n', CRLF: '\r\n', CR: '\r'}
#: BOM по кодеку (порядок важен: UTF-32 LE начинается с BOM UTF-16 LE).
BOMS = ((codecs.BOM_UTF32_LE, 'utf-32-le'), (codecs.BOM_UTF32_BE, 'utf-32-be'), (codecs.BOM_UTF8, 'utf-8'),
        (codecs.BOM_UTF16_LE, 'utf-16-le'), (codecs.BOM_UTF16_BE, 'utf-16-be'))
#: Имена `[encoding].write_new` и аргумента `encoding`, которые не имена кодеков Python.
ALIASES = {'utf8': ('utf-8', b''), 'utf8_bom': ('utf-8', codecs.BOM_UTF8)}
#: Доля управляющих байтов шапки, с которой файл считается бинарным. Физика: в тексте управляющие — табы и
#: переводы строк (они не считаются), остальные — единицы на мегабайт; в бинарном формате — заметная доля шапки.
CONTROL_SHARE = 0.3
_TEXT_CONTROLS = frozenset(b'\t\n\r\f\b\x1b')


@dataclasses.dataclass(frozen=True)
class Decoded:
    """Прочитанный текст: строка (переводы строк как в файле), кодек, BOM, стиль переводов строк, были ли битые
    байты, откуда кодировка (`param` — дал агент, `bom`, `detected`), уверенность детекта."""
    text: str
    codec: str
    bom: bytes
    newline: str
    damaged: bool
    source: str
    confidence: float = 1.0


class EncodingError(ValueError):
    """Кодировки нет или текст в ней не представим — текст ответа агенту."""


def resolve_codec(name):
    """Имя от агента или настроек → (кодек Python, BOM при записи) либо `EncodingError`."""
    if name in ALIASES:
        return ALIASES[name]
    try:
        return codecs.lookup(name).name, b''
    except LookupError:
        raise EncodingError(name) from None


def newline_style(text):
    crlf = text.count('\r\n')
    lf = text.count('\n') - crlf
    cr = text.count('\r') - crlf
    present = [style for style, count in ((CRLF, crlf), (LF, lf), (CR, cr)) if count]
    if not present:
        return NONE
    return present[0] if len(present) == 1 else MIXED


def looks_binary(sample):
    """Бинарный ли файл по шапке: NUL вне UTF-16/32 с BOM либо большая доля управляющих байтов."""
    if not sample:
        return False
    for bom, codec in BOMS:
        if sample.startswith(bom):
            return False
    if b'\x00' in sample:
        return True
    controls = sum(1 for byte in sample if byte < 32 and byte not in _TEXT_CONTROLS)
    return controls / len(sample) > CONTROL_SHARE


def _split_bom(data):
    for bom, codec in BOMS:
        if data.startswith(bom):
            return bom, codec, data[len(bom):]
    return b'', None, data


def decode(data, encoding=None, *, detect=True):
    """Байты файла → `Decoded`. `encoding` от агента — без детекта; иначе BOM, затем детект ядра по образцу
    `[encoding].sample_size` (выключен — UTF-8). Битые байты — заменой «�» с пометкой."""
    bom, bom_codec, body = _split_bom(data)
    if encoding is not None:
        codec, _bom = resolve_codec(encoding)
        source, confidence = 'param', 1.0
        if bom_codec is not None and codecs.lookup(bom_codec).name != codecs.lookup(codec).name:
            body, bom = data, b''               # BOM другой кодировки — данные агентовой кодировки, BOM не наш
    elif bom_codec is not None:
        codec, source, confidence = bom_codec, 'bom', 1.0
    elif detect:
        codec, confidence = state.CTX.kernel_detect_text_encoding_non_atomic(body[:state.SETTINGS.encoding.sample_size])
        codec, source = codecs.lookup(codec).name, 'detected'
        if codec in ('utf-8-sig',):
            codec = 'utf-8'
    else:
        codec, source, confidence = 'utf-8', 'detected', 1.0
    try:
        text = body.decode(codec)
        damaged = False
    except UnicodeDecodeError:
        text = body.decode(codec, errors='replace')
        damaged = True
    return Decoded(text, codec, bom, newline_style(text), damaged, source, confidence)


def _newline_for_new():
    style = state.SETTINGS.encoding.newline_new
    if style == 'os':
        return CRLF if state.PLATFORM == 'win32' else LF
    return style


def convert_newlines(text, style):
    """Переводы строк текста агента → стиль файла; `mixed`/`none` у файла — текст как дали."""
    if style not in NEWLINE_TEXT:
        return text
    unified = text.replace('\r\n', '\n').replace('\r', '\n')
    return unified.replace('\n', NEWLINE_TEXT[style]) if style != LF else unified


def encode_like(text, decoded):
    """Текст → байты в кодировке, с BOM и стилем переводов строк прочитанного файла."""
    data = convert_newlines(text, decoded.newline).encode(decoded.codec)
    return decoded.bom + data


def encode_new(text, encoding=None):
    """Текст нового файла → байты: кодировка агента или `[encoding].write_new`, переводы строк `newline_new`."""
    codec, bom = resolve_codec(encoding or state.SETTINGS.encoding.write_new)
    data = convert_newlines(text, _newline_for_new()).encode(codec)
    return bom + data


def unencodable(text, codec):
    """Первый символ, которого нет в кодировке: (номер строки с единицы, символ) либо `None`."""
    try:
        text.encode(codec)
        return None
    except UnicodeEncodeError as error:
        return text.count('\n', 0, error.start) + 1, text[error.start]
