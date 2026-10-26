# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Чтение потока YAML (спека 1.2.2 §5.1–§5.4): байты → текст по метке порядка байт или по нулям первых байт
(UTF-8 / UTF-16 / UTF-32), проверка допустимых символов, место в тексте → строка и позиция.

Текст не нормализуется: переводы строк `\\r\\n`, `\\r`, `\\n` сканер понимает сам, и позиции узлов указывают в исходный
текст — на этом стоит круговая правка документа (`document.py`)."""

__all__ = ('decode', 'check_printable', 'Source')

import bisect
import re

from kernel.lib.yaml.errors import YamlError, YamlLimitError
from kernel.lib.yaml.limits import MAX_INPUT, check_input

#: Допустимые символы потока (c-printable, §5.1); всё прочее — ошибка чтения с местом.
_NOT_PRINTABLE = re.compile('[^\x09\x0A\x0D\x20-\x7E\x85\xA0-퟿-�\U00010000-\U0010FFFF]')
_BREAK = re.compile('\r\n|\r|\n')

#: Метки порядка байт (§5.2) — от длинной к короткой: UTF-32LE начинается с метки UTF-16LE.
_BOMS = (
    (b'\x00\x00\xfe\xff', 'utf-32-be'),
    (b'\xff\xfe\x00\x00', 'utf-32-le'),
    (b'\xef\xbb\xbf', 'utf-8'),
    (b'\xfe\xff', 'utf-16-be'),
    (b'\xff\xfe', 'utf-16-le'),
)


def _sniff(data):
    """Кодировка без метки: первый символ потока — ASCII, по нулям вокруг него (§5.2, таблица 5.1)."""
    head = data[:4]
    if len(head) >= 4 and head[:3] == b'\x00\x00\x00':
        return 'utf-32-be'
    if len(head) >= 4 and head[1:4] == b'\x00\x00\x00':
        return 'utf-32-le'
    if len(head) >= 2 and head[0] == 0:
        return 'utf-16-be'
    if len(head) >= 2 and head[1] == 0:
        return 'utf-16-le'
    return 'utf-8'


def decode(data):
    """`str` — как есть; `bytes` — по метке или по нулям; битая кодировка — `YamlError` вида `read` с местом."""
    if isinstance(data, str):
        check_input(data)
        return data
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(f'YAML читается из str или bytes, а не из {type(data).__name__}')
    data = bytes(data)
    if len(data) > MAX_INPUT * 4:
        raise YamlLimitError(f'поток YAML длиной {len(data)} байт больше потолка')
    encoding, skip = None, 0
    for bom, name in _BOMS:
        if data.startswith(bom):
            encoding, skip = name, len(bom)
            break
    if encoding is None:
        encoding = _sniff(data)
    try:
        text = data[skip:].decode(encoding)
    except UnicodeDecodeError as error:
        prefix = data[skip:skip + error.start].decode(encoding, errors='replace')
        line = prefix.count('\n') + 1
        column = len(prefix) - (prefix.rfind('\n') + 1) + 1
        raise YamlError(f'поток не в кодировке {encoding}: {error.reason}', line, column, 'read') from None
    check_input(text)
    return text


def check_printable(text, source=None):
    """Недопустимый символ (управляющий, суррогат) — ошибка чтения с местом."""
    found = _NOT_PRINTABLE.search(text)
    if found is not None:
        line, column = (source or Source(text)).locate(found.start())
        raise YamlError(f'недопустимый символ U+{ord(found.group()):04X}', line, column, 'read')


class Source:
    """Текст и таблица начал строк (строится по первому запросу места): позиция → (строка, позиция) с единицы."""

    __slots__ = ('text', '_starts')

    def __init__(self, text):
        self.text = text
        self._starts = None

    def starts(self):
        if self._starts is None:
            self._starts = [0] + [found.end() for found in _BREAK.finditer(self.text)]
        return self._starts

    def locate(self, position):
        starts = self.starts()
        index = bisect.bisect_right(starts, position) - 1
        return index + 1, position - starts[index] + 1

    def line_start(self, position):
        """Начало строки, в которой лежит позиция."""
        starts = self.starts()
        return starts[bisect.bisect_right(starts, position) - 1]

    def line_end(self, position):
        """Конец строки (позиция перевода строки или конец текста), в которой лежит позиция."""
        text = self.text
        end = position
        while end < len(text) and text[end] not in '\r\n':
            end += 1
        return end

    def next_line(self, position):
        """Начало следующей строки после позиции конца строки (за переводом строки); конец текста — он сам."""
        text = self.text
        end = self.line_end(position)
        if text.startswith('\r\n', end):
            return end + 2
        return end + 1 if end < len(text) else end
