# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Parse the same path declarations in rights checks and in the tool adapters."""
from typing import NamedTuple

MODES = {'r': 'ro', 'w': 'wo', 'rw': 'rw'}
POLICY_MODES = (*MODES, 'deny', 'hide_and_deny')
BASE_KEY = 'path_access.working_dir'
MAX_PATH_LENGTH = 4096
_CONTROLS = frozenset(map(chr, range(0x20))) | frozenset(map(chr, range(0x7f, 0xa1))) | {'\u2028', '\u2029'}
_SEPARATORS = ',;'
_DOT_SEGMENTS = frozenset(('.', '..'))
_REASONS = {
    'text': ('ожидается текст', 'expected text'),
    'control': ('управляющий символ или неразрывный пробел', 'control character or non-breaking space'),
    'mode': ('после пути укажи режим r, w или rw', 'specify mode r, w or rw after the path'),
    'policy_mode': ('ожидается режим r, w, rw, deny или hide_and_deny',
                    'expected mode r, w, rw, deny or hide_and_deny'),
    'path': ('пустой путь', 'empty path'),
    'length': (f'путь длиннее {MAX_PATH_LENGTH} символов', f'path exceeds {MAX_PATH_LENGTH} characters'),
    'dot': ('сегменты пути «.» и «..» запрещены', 'path segments «.» and «..» are forbidden'),
    'empty': ('пустая запись между разделителями', 'empty entry between separators'),
    'quote': ('путь в кавычках не закрыт', 'quoted path is not closed'),
    'quoting': ('возьми весь путь в двойные кавычки', 'enclose the whole path in double quotes'),
    'list': ('после list: нужна хотя бы одна запись', 'list: requires at least one entry'),
}


class Entry(NamedTuple):
    path: str
    mode: str
    line: int
    column: int


class ParseError(ValueError):
    def __init__(self, line, column, reason):
        self.line = line
        self.column = column
        self.reason = reason
        super().__init__(self.message('en'))

    def message(self, language):
        ru, en = _REASONS[self.reason]
        if language == 'en':
            return f'paths, line {self.line}, column {self.column}: {en}'
        return f'paths, строка {self.line}, столбец {self.column}: {ru}'


def _entry(path, mode, line, column, modes):
    if mode not in modes:
        raise ParseError(line, column, 'policy_mode' if modes is POLICY_MODES else 'mode')
    if not path:
        raise ParseError(line, column, 'path')
    if len(path) > MAX_PATH_LENGTH:
        raise ParseError(line, column, 'length')
    if _DOT_SEGMENTS.intersection(path.replace('\\', '/').split('/')):
        raise ParseError(line, column, 'dot')
    return Entry(path, mode, line, column)


def _unquoted(record, line, column, modes):
    path, sep, mode = record.rpartition(' ')
    if not sep:
        return _entry('', mode, line, column, modes)
    return _entry(path.rstrip(' '), mode, line, column, modes)


def _skip_spaces(row, start):
    while start < len(row) and row[start] == ' ':
        start += 1
    return start


def _unquoted_end(row, line, start, modes):
    longest = max(map(len, modes))
    for end in range(start, len(row)):
        char = row[end]
        if char == '"':
            raise ParseError(line, end + 1, 'quoting')
        if char not in _SEPARATORS:
            continue
        last = end - 1
        while last >= start and row[last] == ' ':
            last -= 1
        boundary = row.rfind(' ', max(start, last - longest), last + 1)
        if boundary >= start and row[boundary + 1:last + 1] in modes:
            return end
    return len(row)


def _quoted_entry(row, line, start, modes):
    column = start + 1
    quote = row.find('"', start + 1)
    if quote < 0:
        raise ParseError(line, column, 'quote')
    mode_start = _skip_spaces(row, quote + 1)
    if mode_start == quote + 1:
        raise ParseError(line, column, 'policy_mode' if modes is POLICY_MODES else 'mode')
    mode_end = mode_start
    while mode_end < len(row) and row[mode_end] not in ' ,;':
        mode_end += 1
    stop = _skip_spaces(row, mode_end)
    if stop < len(row) and row[stop] not in _SEPARATORS:
        raise ParseError(line, column, 'policy_mode' if modes is POLICY_MODES else 'mode')
    return _entry(row[start + 1:quote], row[mode_start:mode_end], line, column, modes), stop


def _list_entries(row, line, start, modes):
    while start < len(row):
        if row[start] == '"':
            entry, end = _quoted_entry(row, line, start, modes)
        else:
            end = _unquoted_end(row, line, start, modes)
            entry = _unquoted(row[start:end].rstrip(' '), line, start + 1, modes)
        yield entry
        start = _skip_spaces(row, end + 1)
        if start < len(row) and row[start] in _SEPARATORS:
            raise ParseError(line, start + 1, 'empty')


def _lines(text):
    start = 0
    while start < len(text):
        end = text.find('\n', start)
        if end == -1:
            yield text[start:]
            return
        stop = end - 1 if end > start and text[end - 1] == '\r' else end
        yield text[start:stop]
        start = end + 1


def parse(text, *, policy=False):
    """Yield entries with one-based positions. Only an explicit first line `list:` opts into inline separators."""
    if text is None:
        return
    if not isinstance(text, str):
        raise ParseError(1, 1, 'text')
    modes = POLICY_MODES if policy else MODES
    first = True
    header = None
    found = False
    for line, raw in enumerate(_lines(text), 1):
        control = next((column for column, char in enumerate(raw, 1) if char in _CONTROLS), None)
        if control is not None:
            raise ParseError(line, control, 'control')
        row = raw.rstrip(' ')
        if not row:
            continue
        start = _skip_spaces(row, 0)
        if first:
            first = False
            if row[start:] == 'list:':
                header = line, start + 1
                continue
        found = True
        if header:
            yield from _list_entries(row, line, start, modes)
        else:
            yield _unquoted(row[start:], line, start + 1, modes)
    if header and not found:
        raise ParseError(*header, 'list')
