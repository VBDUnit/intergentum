# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Parse the same path declarations in rights checks and in the tool adapters."""
from typing import NamedTuple

MODES = {'r': 'ro', 'w': 'wo', 'rw': 'rw'}
# Values leaving the request parser always use the three canonical spellings.
_REQUEST_MODES = {
    **{mode: mode for mode in MODES}, 'wr': 'rw', 'read': 'r', 'write': 'w',
    'read only': 'r', 'write only': 'w', 'read write': 'rw', 'write read': 'rw',
    'readwrite': 'rw', 'writeread': 'rw',
}
_MODE_WORDS = frozenset(word for spelling in _REQUEST_MODES for word in spelling.split())
POLICY_MODES = (*MODES, 'deny', 'hide_and_deny')
BASE_KEY = 'path_access.working_dir'
MAX_PATH_LENGTH = 4096
_CONTROLS = frozenset(map(chr, range(0x20))) | frozenset(map(chr, range(0x7f, 0xa1))) | {'\u2028', '\u2029'}
_SEPARATORS = ',;'
_DOT_SEGMENTS = frozenset(('.', '..'))
_REASONS = {
    'text': ('ожидается текст', 'expected text'),
    'control': ('замени управляющий символ или неразрывный пробел обычным пробелом',
                'use ordinary spaces instead of control characters or non-breaking spaces'),
    'spacing': ('между закрывающей кавычкой и режимом нужен пробел',
                'add a space between the closing quote and the mode'),
    'separator': ('после режима раздели записи переводом строки, запятой или точкой с запятой',
                  'separate entries after the mode with a newline, comma or semicolon'),
    'missing_mode': ('после {path} укажи режим r, w или rw', 'add mode r, w or rw after {path}'),
    'invalid_mode': ('после {path} указан режим {mode}. В конце записи нужен r, w или rw',
                     'found {mode} after {path}. End the entry with mode r, w or rw'),
    'policy_mode': ('ожидается режим r, w, rw, deny или hide_and_deny',
                    'expected mode r, w, rw, deny or hide_and_deny'),
    'path': ('пустой путь', 'empty path'),
    'length': (f'путь длиннее {MAX_PATH_LENGTH} символов', f'path exceeds {MAX_PATH_LENGTH} characters'),
    'dot': ('сегменты пути «.» и «..» запрещены', 'path segments «.» and «..» are forbidden'),
    'empty': ('пустая запись между разделителями. Убери лишний знак или заключи следующий путь в кавычки',
              'empty entry between separators. Remove one separator or quote the next path'),
    'quote': ('закрой двойную кавычку после пути и добавь режим', 'close the double quote after the path and add its mode'),
    'quoting': ('возьми весь путь в двойные кавычки и удвой внутренние кавычки',
                'enclose the entire path in double quotes and double any quotes inside'),
    'list': ('после list: нужна хотя бы одна запись', 'list: requires at least one entry'),
}


class Entry(NamedTuple):
    path: str
    mode: str
    line: int
    column: int


class ParseError(ValueError):
    def __init__(self, line, column, reason, **details):
        self.line = line
        self.column = column
        self.reason = reason
        self.details = {key: repr(value[:80] + ('…' if len(value) > 80 else '')) for key, value in details.items()}
        super().__init__(self.message('en'))

    def message(self, language):
        ru, en = _REASONS[self.reason]
        if language == 'en':
            return f'paths, line {self.line}, column {self.column}: {en.format(**self.details)}'
        return f'paths, строка {self.line}, столбец {self.column}: {ru.format(**self.details)}'


def _entry(path, mode, line, column, modes):
    if modes is MODES:
        mode = _REQUEST_MODES.get(mode, mode)
    if mode not in modes:
        if modes is POLICY_MODES:
            raise ParseError(line, column, 'policy_mode')
        if not mode:
            raise ParseError(line, column, 'missing_mode', path=path)
        raise ParseError(line, column, 'invalid_mode', path=path, mode=mode)
    if not path:
        raise ParseError(line, column, 'path')
    if len(path) > MAX_PATH_LENGTH:
        raise ParseError(line, column, 'length')
    if path != '.' and _DOT_SEGMENTS.intersection(path.replace('\\', '/').split('/')):
        raise ParseError(line, column, 'dot')
    return Entry(path, mode, line, column)


def _unquoted(record, line, column, modes):
    path, sep, mode = record.rpartition(' ')
    if modes is MODES and mode in ('only', 'read', 'write'):
        prefix, space, first = path.rstrip(' ').rpartition(' ')
        pair = first + ' ' + mode
        if space and pair in _REQUEST_MODES:
            path, mode = prefix, pair
    if not sep:
        if modes is MODES and mode not in modes:
            raise ParseError(line, column, 'missing_mode', path=record)
        return _entry('', mode, line, column, modes)
    return _entry(path.rstrip(' '), mode, line, column, modes)


def _skip_spaces(row, start):
    while start < len(row) and row[start] == ' ':
        start += 1
    return start


def _unquoted_end(row, line, start, modes):
    endings = _MODE_WORDS if modes is MODES else modes
    longest = max(map(len, endings))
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
        if boundary >= start and row[boundary + 1:last + 1] in endings:
            if modes is MODES and row[boundary + 1:last + 1] == 'only':
                prev = boundary
                while prev > start and row[prev - 1] == ' ':
                    prev -= 1
                if not row.endswith((' read', ' write'), start, prev):
                    continue
            return end
    return len(row)


def _quoted_entry(row, line, start, modes):
    column = start + 1
    quote = row.find('"', start + 1)
    # Doubled quotes are literal only in agent input. Stored policies keep their original grammar.
    if modes is MODES:
        while quote >= 0 and row.startswith('""', quote):
            quote = row.find('"', quote + 2)
    if quote < 0:
        raise ParseError(line, column, 'quote')
    path = row[start + 1:quote]
    if modes is MODES:
        path = path.replace('""', '"')
    mode_start = _skip_spaces(row, quote + 1)
    if mode_start == quote + 1 and mode_start < len(row) and row[mode_start] not in _SEPARATORS:
        raise ParseError(line, mode_start + 1, 'spacing')
    mode_end = mode_start
    while mode_end < len(row) and row[mode_end] not in ' ,;':
        mode_end += 1
    mode = row[mode_start:mode_end]
    stop = _skip_spaces(row, mode_end)
    if modes is MODES and mode in ('read', 'write') and stop > mode_end:
        second_end = stop
        while second_end < len(row) and row[second_end] not in ' ,;':
            second_end += 1
        pair = mode + ' ' + row[stop:second_end]
        if pair in _REQUEST_MODES:
            mode = pair
            stop = _skip_spaces(row, second_end)
    if stop < len(row) and row[stop] not in _SEPARATORS:
        raise ParseError(line, stop + 1, 'separator')
    return _entry(path, mode, line, column, modes), stop


def _list_entries(row, line, start, modes):
    while start < len(row):
        if row[start] == '"':
            entry, end = _quoted_entry(row, line, start, modes)
        else:
            end = _unquoted_end(row, line, start, modes)
            entry = _unquoted(row[start:end].rstrip(' '), line, start + 1, modes)
        start = _skip_spaces(row, end + 1)
        if modes is MODES and entry.mode in ('r', 'w') and start < len(row):
            token_end = start
            while token_end < len(row) and row[token_end] not in ' ,;':
                token_end += 1
            stop = _skip_spaces(row, token_end)
            opposite = 'w' if entry.mode == 'r' else 'r'
            if (stop == len(row) or row[stop] in _SEPARATORS) and _REQUEST_MODES.get(row[start:token_end]) == opposite:
                entry = entry._replace(mode='rw')
                start = _skip_spaces(row, stop + 1)
        yield entry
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
    """Yield entries with one-based positions. Saved policies require the original `list:` opt-in for inline separators."""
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
        if not policy or header:
            yield from _list_entries(row, line, start, modes)
        else:
            yield _unquoted(row[start:], line, start + 1, modes)
    if header and not found:
        raise ParseError(*header, 'list')
