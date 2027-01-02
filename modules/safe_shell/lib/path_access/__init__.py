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
# Limit the echoed path in errors and corrections, preserving the separator and mode.
_EXCERPT_LIMIT = 80
_REASONS = {
    'text': ('ожидается текст', 'expected text'),
    'control': ('замени управляющий символ или неразрывный пробел обычным пробелом',
                'use ordinary spaces instead of control characters or non-breaking spaces'),
    'spacing': ('между закрывающей кавычкой и режимом нужен пробел',
                'add a space between the closing quote and the mode'),
    'separator': ('после режима раздели записи переводом строки, запятой или точкой с запятой',
                  'separate entries after the mode with a newline, comma or semicolon'),
    'missing_mode': ('после {path} укажи через пробел режим r, w или rw, например report.xlsx w',
                     'add mode r, w or rw after {path} separated by a space, e.g. report.xlsx w'),
    'array': ('укажи путь и режим в каждой строке текста, например report.xlsx w',
              'use one path and mode per line of text, e.g. report.xlsx w'),
    'drive': ('для диска укажи путь вида C:/ rw, для однобуквенного имени отдели режим пробелом',
              'use C:/ rw for a drive or separate a single-letter filename and its mode with a space'),
    'ambiguous': ('укажи один путь и один режим в строке. Имя с разделителями или режимом на конце '
                  'заключи в кавычки, например "shots r, final" r',
                  'write one path and one mode per line. Quote names containing separators or ending '
                  'in a mode, e.g. "shots r, final" r'),
    'invalid_mode': ('после {path} указан режим {mode}. В конце записи нужен r, w или rw',
                     'found {mode} after {path}. End the entry with mode r, w or rw'),
    'policy_mode': ('ожидается режим r, w, rw, deny или hide_and_deny',
                    'expected mode r, w, rw, deny or hide_and_deny'),
    'path': ('пустой путь. Укажи путь и один режим на одной строке, например report.xlsx rw',
             'empty path. Put the path and one mode on the same line, e.g. report.xlsx rw'),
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


def _excerpt(text):
    return text if len(text) <= _EXCERPT_LIMIT else text[:_EXCERPT_LIMIT] + '…'


class Corrections:
    """Keep one example for the final tool response, independently of rule reduction."""

    def __init__(self):
        self._example = None

    def record(self, spelling, separator, mode):
        if self._example is None:
            name = _excerpt(spelling)
            self._example = repr(name + separator + mode), repr(name + ' ' + mode)

    def notes(self, language):
        if self._example is None:
            return ()
        original, canonical = self._example
        if language == 'en':
            return (f'In paths, interpreted {original} as {canonical}. Separate the mode with a space next time.',)
        return (f'В paths запись {original} прочитана как {canonical}. В следующий раз отделяй режим пробелом.',)


class ParseError(ValueError):
    def __init__(self, line, column, reason, **details):
        self.line = line
        self.column = column
        self.reason = reason
        self.details = {key: repr(_excerpt(value)) for key, value in details.items()}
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


def _unquoted_parts(record, modes):
    path, sep, mode = record.rpartition(' ')
    if modes is MODES and mode in ('only', 'read', 'write'):
        prefix, space, first = path.rstrip(' ').rpartition(' ')
        pair = first + ' ' + mode
        if space and pair in _REQUEST_MODES:
            path, mode = prefix, pair
    return path, sep, mode


def _unquoted(record, line, column, modes):
    path, sep, mode = _unquoted_parts(record, modes)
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


def _quoted_path(row, line, start, modes):
    quote = row.find('"', start + 1)
    # Doubled quotes are literal only in agent input. Stored policies keep their original grammar.
    if modes is MODES:
        while quote >= 0 and row.startswith('""', quote):
            quote = row.find('"', quote + 2)
    if quote < 0:
        raise ParseError(line, start + 1, 'quote')
    path = row[start + 1:quote]
    if modes is MODES:
        path = path.replace('""', '"')
    return path, quote + 1


def _quoted_entry(row, line, start, modes):
    path, end = _quoted_path(row, line, start, modes)
    mode_start = _skip_spaces(row, end)
    if mode_start == end and mode_start < len(row) and row[mode_start] not in _SEPARATORS:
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
    return _entry(path, mode, line, start + 1, modes), stop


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


def _standalone(row, line, start, remaining, corrections):
    """Recover only a whole, otherwise unparseable request row. Never split or combine inline entries."""
    split = max(row.rfind(':'), row.rfind('\t'))
    if split >= start and row[split + 1:] in MODES:
        separator, mode = row[split], row[split + 1:]
    elif line == 1:
        # A failed first row may consume the rest only if it is exactly one mode line.
        mode = next(remaining, '').strip(' ')
        if mode not in MODES or next(remaining, None) is not None:
            return None
        split, separator = len(row), '\n'
    else:
        return None
    spelling = row[start:split]
    if not spelling or spelling.endswith((' ', ':')) or any(char in _CONTROLS for char in spelling):
        return None
    if spelling.startswith('"'):
        path, end = _quoted_path(row, line, start, MODES)
        if end != split:
            return None
    else:
        if separator == ':' and len(spelling) == 1 and spelling.isascii() and spelling.isalpha():
            raise ParseError(line, start + 1, 'drive')
        # A second mode must not change the path or combine with the first mode.
        _, space, word = _unquoted_parts(spelling, MODES)
        _, colon, suffix = spelling.rpartition(':')
        if (any(char in spelling for char in _SEPARATORS + '"') or (space and word in _REQUEST_MODES)
                or (colon and suffix in MODES)):
            raise ParseError(line, start + 1, 'ambiguous')
        path = spelling
    entry = _entry(path, mode, line, start + 1, MODES)
    if corrections is not None:
        corrections.record(spelling, separator, mode)
    return entry


def parse(text, *, policy=False, corrections=None):
    """Yield entries with one-based positions. Saved policies require the original `list:` opt-in for inline separators."""
    if text is None:
        return
    if not isinstance(text, str):
        raise ParseError(1, 1, 'text')
    modes = POLICY_MODES if policy else MODES
    first = True
    header = None
    found = False
    lines = _lines(text)
    for line, raw in enumerate(lines, 1):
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
        control = next((column for column, char in enumerate(row, 1) if char in _CONTROLS), None)
        try:
            if control is not None:
                raise ParseError(line, control, 'control')
            if policy and not header:
                yield _unquoted(row[start:], line, start + 1, modes)
                continue
            # Only the first entry can fail over to a standalone alternative.
            entries = _list_entries(row, line, start, modes)
            initial = next(entries)
        except ParseError as error:
            if policy:
                raise
            if row[start] == '[' and row.endswith(']'):
                raise ParseError(line, start + 1, 'array') from None
            if error.reason not in ('missing_mode', 'invalid_mode', 'spacing', 'control'):
                raise
            entry = _standalone(row, line, start, lines, corrections)
            if entry is None:
                raise
            yield entry
        else:
            yield initial
            yield from entries
    if header and not found:
        raise ParseError(*header, 'list')
