# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сканер YAML 1.2.2 (гл. 6–9): символы → токены с позициями в исходном тексте.

Блочная структура выражается токенами начала и конца коллекций по отступам (стек отступов); неявные ключи
(`ключ: значение` без `? `) распознаются задним числом: каждый узел, который может оказаться ключом, запоминается
«возможным ключом», и встреченное `:` вставляет перед ним токен ключа. Комментарии не выбрасываются — копятся
списком `comments` (позиция начала, конца, текст, одни ли на строке).

Табуляция в отступе блочного контекста — ошибка (как у libyaml); после индикаторов и внутри строки она — пробел.

Лояльный режим (`lenient=True`; решение владельца 10.11, трасса `stable`) — поблажки к однозначным ошибкам текста,
который пишет модель. Только в блочном контексте и только у значения, начатого на строке своего ключа (после `ключ: `):
- двоеточие в значении — `: ` в простом скаляре текст до конца строки (стандарт такую строку отвергает: вложенный
  ключ на строке ключа запрещён); строки продолжения — по стандарту: там `: ` двусмысленно;
- кавычки — скаляр в кавычках не закрыт, или за закрывающей кавычкой на той же строке не пробелы и не комментарий
  (стандарт отвергает оба случая): весь остаток строки — простой скаляр как написан, кавычки — часть текста.
Правильный YAML лояльный режим читает ровно как обычный: поблажка срабатывает только там, где стандарт отказал бы.
"""

__all__ = ('Token', 'Scanner', 'Comment', 'KINDS')

from kernel.lib.yaml.errors import YamlError
from kernel.lib.yaml.limits import MAX_PLAIN_KEY

STREAM_START = 'stream-start'
STREAM_END = 'stream-end'
DIRECTIVE = 'directive'
DOCUMENT_START = 'document-start'
DOCUMENT_END = 'document-end'
BLOCK_SEQUENCE_START = 'block-sequence-start'
BLOCK_MAPPING_START = 'block-mapping-start'
BLOCK_END = 'block-end'
FLOW_SEQUENCE_START = 'flow-sequence-start'
FLOW_SEQUENCE_END = 'flow-sequence-end'
FLOW_MAPPING_START = 'flow-mapping-start'
FLOW_MAPPING_END = 'flow-mapping-end'
BLOCK_ENTRY = 'block-entry'
FLOW_ENTRY = 'flow-entry'
KEY = 'key'
VALUE = 'value'
ALIAS = 'alias'
ANCHOR = 'anchor'
TAG = 'tag'
SCALAR = 'scalar'

KINDS = (STREAM_START, STREAM_END, DIRECTIVE, DOCUMENT_START, DOCUMENT_END, BLOCK_SEQUENCE_START,
         BLOCK_MAPPING_START, BLOCK_END, FLOW_SEQUENCE_START, FLOW_SEQUENCE_END, FLOW_MAPPING_START,
         FLOW_MAPPING_END, BLOCK_ENTRY, FLOW_ENTRY, KEY, VALUE, ALIAS, ANCHOR, TAG, SCALAR)

#: Стили скаляров.
PLAIN, SINGLE, DOUBLE, LITERAL, FOLDED = 'plain', "'", '"', '|', '>'

_EOF = '\0'
_BLANK = ' \t\r\n\0'
_BREAK = '\r\n'
_FLOW_INDICATORS = ',[]{}'
_WORD = frozenset('0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-')
_URI = _WORD | frozenset("#;/?:@&=+$,_.!~*'()[]%")
#: Символ тега (ns-tag-char): символ URI без `!` и без индикаторов flow.
_TAG_CHAR = _URI - frozenset('!,[]{}')
_HEX = frozenset('0123456789abcdefABCDEF')

#: Экранирования строки в двойных кавычках (§5.7).
_ESCAPES = {
    '0': '\0', 'a': '\x07', 'b': '\x08', 't': '\t', '\t': '\t', 'n': '\n', 'v': '\x0b', 'f': '\x0c', 'r': '\r',
    'e': '\x1b', ' ': ' ', '"': '"', '/': '/', '\\': '\\', 'N': '\x85', '_': '\xa0', 'L': ' ', 'P': ' ',
}
_ESCAPE_CODES = {'x': 2, 'u': 4, 'U': 8}

#: Хвост блочного скаляра (chomping): `-` — без переводов строк, по умолчанию — один, `+` — все.
STRIP, CLIP, KEEP = 'strip', 'clip', 'keep'


class Token:
    __slots__ = ('kind', 'start', 'end', 'value', 'style')

    def __init__(self, kind, start, end, value=None, style=None):
        self.kind = kind
        self.start = start
        self.end = end
        self.value = value
        self.style = style

    def __repr__(self):
        return f'Token({self.kind}, {self.start}..{self.end}, {self.value!r})'


class Comment:
    """Комментарий: `start`, `end` — позиции `#` и конца строки, `text` — с `#`, `own_line` — один на строке."""

    __slots__ = ('start', 'end', 'text', 'own_line')

    def __init__(self, start, end, text, own_line):
        self.start = start
        self.end = end
        self.text = text
        self.own_line = own_line

    def __repr__(self):
        return f'Comment({self.start}, {self.text!r})'


class _SimpleKey:
    __slots__ = ('token_number', 'required', 'position', 'line', 'column')

    def __init__(self, token_number, required, position, line, column):
        self.token_number = token_number
        self.required = required
        self.position = position
        self.line = line
        self.column = column


class Scanner:
    """Поток токенов по тексту: `peek()` / `take()` / `check(*kinds)`. Позиции токенов — индексы в `text`."""

    def __init__(self, text, source, *, lenient=False):
        self.text = text
        self.lenient = lenient
        self.value_line = -1                 # строка последнего `:` значения в блочном контексте (лояльный режим)
        self.source = source
        self.length = len(text)
        self.position = 1 if text.startswith('﻿') else 0
        self.line = 0
        self.line_begin = self.position      # метка порядка байт — не колонка
        self.done = False
        self.flow_level = 0
        self.tokens = []
        self.taken = 0
        self.indent = -1
        self.indents = []
        self.allow_simple_key = True
        self.possible_keys = {}
        self.line_has_token = False
        self.json_end = -1                   # позиция сразу за скаляром в кавычках или концом flow-коллекции
        self.comments = []
        self.tokens.append(Token(STREAM_START, 0, 0))

    # --- поток токенов ---

    def check(self, *kinds):
        self._fill()
        return bool(self.tokens) and self.tokens[0].kind in kinds

    def peek(self):
        self._fill()
        return self.tokens[0] if self.tokens else None

    def take(self):
        self._fill()
        self.taken += 1
        return self.tokens.pop(0)

    def _fill(self):
        while self._need_more():
            self._fetch()

    def _need_more(self):
        if self.done:
            return False
        if not self.tokens:
            return True
        self._stale_keys()
        return any(key.token_number == self.taken for key in self.possible_keys.values())

    # --- символы ---

    def ch(self, offset=0):
        index = self.position + offset
        return self.text[index] if index < self.length else _EOF

    @property
    def column(self):
        return self.position - self.line_begin

    def forward(self, count=1):
        """Сдвиг на `count` символов без переводов строк (переводы — `take_break`)."""
        self.position += count

    def take_break(self):
        """Перевод строки (`\\r\\n`, `\\r`, `\\n`) → `\\n`; не перевод — пустая строка."""
        ch = self.ch()
        if ch == '\r':
            self.position += 2 if self.ch(1) == '\n' else 1
        elif ch == '\n':
            self.position += 1
        else:
            return ''
        self.line += 1
        self.line_begin = self.position
        return '\n'

    def error(self, message, position=None):
        line, column = self.source.locate(self.position if position is None else position)
        raise YamlError(message, line, column, 'scan')

    def at_document_marker(self):
        """`---` или `...` с нулевой колонки и за ними пробел, перевод строки или конец текста."""
        if self.column != 0:
            return False
        head = self.text[self.position:self.position + 3]
        return head in ('---', '...') and self.ch(3) in _BLANK

    # --- выбор токена ---

    def _fetch(self):
        self._skip_to_token()
        self._stale_keys()
        self._unwind_indent(self.column)
        ch = self.ch()
        if ch == _EOF and self.position >= self.length:
            return self._fetch_stream_end()
        if ch == '%' and self.column == 0:
            return self._fetch_directive()
        if self.at_document_marker():
            return self._fetch_document_marker(DOCUMENT_START if ch == '-' else DOCUMENT_END)
        self.line_has_token = True
        if ch == '[':
            return self._fetch_flow_start(FLOW_SEQUENCE_START)
        if ch == '{':
            return self._fetch_flow_start(FLOW_MAPPING_START)
        if ch == ']':
            return self._fetch_flow_end(FLOW_SEQUENCE_END)
        if ch == '}':
            return self._fetch_flow_end(FLOW_MAPPING_END)
        if ch == ',':
            return self._fetch_flow_entry()
        if ch == '-' and self.ch(1) in _BLANK:
            return self._fetch_block_entry()
        if ch == '?' and (self.ch(1) in _BLANK or (self.flow_level and self.ch(1) in _FLOW_INDICATORS)):
            return self._fetch_key()
        if ch == ':' and self._is_value():
            return self._fetch_value()
        if ch == '*':
            return self._fetch_anchor(ALIAS)
        if ch == '&':
            return self._fetch_anchor(ANCHOR)
        if ch == '!':
            return self._fetch_tag()
        if ch in '|>' and not self.flow_level:
            return self._fetch_block_scalar(ch == '>')
        if ch in '\'"':
            return self._fetch_quoted(ch == '"')
        if self._is_plain_start():
            return self._fetch_plain()
        if ch == '\t':
            self.error('табуляция в отступе: отступы — пробелами')
        self.error(f'символ «{ch}» не начинает ни один узел')

    def _skip_to_token(self):
        """Пробелы, комментарии, переводы строк до следующего токена. В блочном контексте перевод строки снова
        разрешает неявный ключ; таб в отступе перед содержимым — ошибка."""
        while True:
            tab = -1
            while True:
                ch = self.ch()
                if ch == ' ':
                    self.position += 1
                elif ch == '\t':
                    if tab < 0 and not self.line_has_token:
                        tab = self.position
                    self.position += 1
                else:
                    break
            ch = self.ch()
            if ch == '#' and (self.position == 0 or self.text[self.position - 1] in ' \t\r\n﻿'):
                start = self.position
                end = start
                while end < self.length and self.text[end] not in _BREAK:
                    end += 1
                self.comments.append(Comment(start, end, self.text[start:end], not self.line_has_token))
                self.position = end
                ch = self.ch()
            if ch in _BREAK:
                self.take_break()
                self.line_has_token = False
                if not self.flow_level:
                    self.allow_simple_key = True
                continue
            if tab >= 0 and not self.flow_level and not (ch == _EOF and self.position >= self.length):
                self.error('табуляция в отступе: отступы — пробелами', tab)
            return

    # --- возможные неявные ключи ---

    def _stale_keys(self):
        for level, key in list(self.possible_keys.items()):
            if key.line != self.line or self.position - key.position > MAX_PLAIN_KEY:
                if key.required:
                    self.error('ожидалось «:» после ключа (неявный ключ — на одной строке, не длиннее '
                               f'{MAX_PLAIN_KEY} символов)', key.position)
                del self.possible_keys[level]

    def _save_key(self):
        required = not self.flow_level and self.indent == self.column
        if self.allow_simple_key:
            self._remove_key()
            self.possible_keys[self.flow_level] = _SimpleKey(self.taken + len(self.tokens), required,
                                                             self.position, self.line, self.column)

    def _remove_key(self):
        key = self.possible_keys.pop(self.flow_level, None)
        if key is not None and key.required:
            self.error('ожидалось «:» после ключа', key.position)

    # --- отступы ---

    def _unwind_indent(self, column):
        if self.flow_level:
            return
        while self.indent > column:
            self.tokens.append(Token(BLOCK_END, self.position, self.position))
            self.indent = self.indents.pop()

    def _add_indent(self, column):
        if self.indent < column:
            self.indents.append(self.indent)
            self.indent = column
            return True
        return False

    # --- токены ---

    def _fetch_stream_end(self):
        self._unwind_indent(-1)
        self._remove_key()
        self.allow_simple_key = False
        self.possible_keys = {}
        if self.flow_level:
            self.error('flow-коллекция не закрыта до конца текста')
        self.tokens.append(Token(STREAM_END, self.position, self.position))
        self.done = True

    def _fetch_document_marker(self, kind):
        self._unwind_indent(-1)
        self._remove_key()
        self.allow_simple_key = False
        if self.flow_level:
            self.error('маркер документа внутри flow-коллекции')
        start = self.position
        self.forward(3)
        self.line_has_token = True
        self.tokens.append(Token(kind, start, self.position))

    def _fetch_flow_start(self, kind):
        self._save_key()
        self.flow_level += 1
        self.allow_simple_key = True
        start = self.position
        self.forward()
        self.tokens.append(Token(kind, start, self.position))

    def _fetch_flow_end(self, kind):
        self._remove_key()
        if not self.flow_level:
            self.error(f'«{self.ch()}» без открывающей скобки')
        self.flow_level -= 1
        self.allow_simple_key = False
        start = self.position
        self.forward()
        self.json_end = self.position
        self.tokens.append(Token(kind, start, self.position))

    def _fetch_flow_entry(self):
        if not self.flow_level:
            self.error('«,» вне flow-коллекции')
        self.allow_simple_key = True
        self._remove_key()
        start = self.position
        self.forward()
        self.tokens.append(Token(FLOW_ENTRY, start, self.position))

    def _fetch_block_entry(self):
        if self.flow_level:
            self.error('«- » внутри flow-коллекции: элементы flow-списка — через запятую')
        if not self.allow_simple_key:
            self.error('элемент списка «- » здесь не допускается')
        if self._add_indent(self.column):
            self.tokens.append(Token(BLOCK_SEQUENCE_START, self.position, self.position))
        self.allow_simple_key = True
        self._remove_key()
        start = self.position
        self.forward()
        self.tokens.append(Token(BLOCK_ENTRY, start, self.position))

    def _fetch_key(self):
        if not self.flow_level:
            if not self.allow_simple_key:
                self.error('ключ «? » здесь не допускается')
            if self._add_indent(self.column):
                self.tokens.append(Token(BLOCK_MAPPING_START, self.position, self.position))
        self.allow_simple_key = not self.flow_level
        self._remove_key()
        start = self.position
        self.forward()
        self.tokens.append(Token(KEY, start, self.position))

    def _is_value(self):
        following = self.ch(1)
        if following in _BLANK:
            return True
        if self.flow_level:
            # §7.4.1: в flow-контексте `:` — значение и вплотную после ключа JSON-вида ("a":1, [x]:y) или перед
            # индикатором flow.
            return following in _FLOW_INDICATORS or self.json_end == self.position
        return False

    def _fetch_value(self):
        key = self.possible_keys.pop(self.flow_level, None)
        if key is not None:
            index = key.token_number - self.taken
            self.tokens.insert(index, Token(KEY, key.position, key.position))
            if not self.flow_level and self._add_indent(key.column):
                self.tokens.insert(index, Token(BLOCK_MAPPING_START, key.position, key.position))
            self.allow_simple_key = False
        else:
            if not self.flow_level:
                if not self.allow_simple_key:
                    self.error('значение «:» здесь не допускается (неявный ключ — на одной строке с «:»)')
                if self._add_indent(self.column):
                    self.tokens.append(Token(BLOCK_MAPPING_START, self.position, self.position))
            self.allow_simple_key = not self.flow_level
            self._remove_key()
        if not self.flow_level:
            self.value_line = self.line
        start = self.position
        self.forward()
        self.tokens.append(Token(VALUE, start, self.position))

    def _fetch_anchor(self, kind):
        self._save_key()
        self.allow_simple_key = False
        start = self.position
        self.forward()
        begin = self.position
        while self.ch() not in _BLANK and self.ch() not in _FLOW_INDICATORS:
            self.position += 1
        name = self.text[begin:self.position]
        if not name:
            self.error(f'пустое имя {"ссылки" if kind == ALIAS else "якоря"}', start)
        self.tokens.append(Token(kind, start, self.position, name))

    def _fetch_tag(self):
        self._save_key()
        self.allow_simple_key = False
        start = self.position
        if self.ch(1) == '<':
            self.forward(2)
            begin = self.position
            while self.ch() not in _BLANK and self.ch() != '>':
                if self.ch() not in _URI:
                    self.error(f'символ «{self.ch()}» в теге «!<…>»')
                self.position += 1
            if self.ch() != '>':
                self.error('тег «!<…>» не закрыт «>»', start)
            suffix = self._decode_uri(self.text[begin:self.position], begin)
            if not suffix:
                self.error('пустой тег «!<>»', start)
            self.forward()
            value = (None, suffix)
        else:
            end = self.position + 1
            while end < self.length and self.text[end] in _WORD:
                end += 1
            if end < self.length and self.text[end] == '!':
                handle = self.text[self.position:end + 1]
                self.position = end + 1
            else:
                handle = '!'
                self.position += 1
            begin = self.position
            while self.ch() in _TAG_CHAR:
                self.position += 1
            suffix = self._decode_uri(self.text[begin:self.position], begin)
            if not suffix and handle != '!':
                self.error(f'у тега «{handle}» нет имени', start)
            value = (handle, suffix)
        following = self.ch()
        if following not in _BLANK and not (self.flow_level and following in _FLOW_INDICATORS):
            self.error(f'символ «{following}» в теге: за тегом — пробел')
        self.tokens.append(Token(TAG, start, self.position, value))

    def _decode_uri(self, text, position):
        """`%XX` — байты UTF-8 (§6.8.1); битая последовательность — ошибка с местом."""
        if '%' not in text:
            return text
        out = bytearray()
        index = 0
        while index < len(text):
            ch = text[index]
            if ch == '%':
                pair = text[index + 1:index + 3]
                if len(pair) != 2 or not all(c in _HEX for c in pair):
                    self.error('«%» в теге — не «%XX»', position + index)
                out.append(int(pair, 16))
                index += 3
            else:
                out.extend(ch.encode('utf-8'))
                index += 1
        try:
            return out.decode('utf-8')
        except UnicodeDecodeError:
            self.error('экранирование «%XX» в теге — не UTF-8', position)

    # --- директивы ---

    def _fetch_directive(self):
        self._unwind_indent(-1)
        self._remove_key()
        self.allow_simple_key = False
        start = self.position
        self.forward()
        begin = self.position
        while self.ch() not in _BLANK:
            self.position += 1
        name = self.text[begin:self.position]
        if not name:
            self.error('пустое имя директивы', start)
        if name == 'YAML':
            self._separation('после %YAML — пробел и версия')
            begin = self.position
            while self.ch() not in _BLANK:
                self.position += 1
            major, dot, minor = self.text[begin:self.position].partition('.')
            if not (dot and major.isdigit() and minor.isdigit() and major.isascii() and minor.isascii()):
                self.error('версия %YAML — «число.число»', begin)
            value = (int(major), int(minor))
        elif name == 'TAG':
            self._separation('после %TAG — пробел и префикс')
            begin = self.position
            if self.ch() != '!':
                self.error('префикс %TAG начинается с «!»', begin)
            end = begin + 1
            while end < self.length and self.text[end] in _WORD:
                end += 1
            if end > begin + 1 and (end >= self.length or self.text[end] != '!'):
                self.error('префикс %TAG — «!», «!!» или «!имя!»', begin)
            if end < self.length and self.text[end] == '!':
                end += 1
            handle = self.text[begin:end]
            self.position = end
            self._separation('после префикса %TAG — пробел и значение')
            begin = self.position
            while self.ch() not in _BLANK:
                if self.ch() not in _URI:
                    self.error(f'символ «{self.ch()}» в значении %TAG')
                self.position += 1
            prefix = self._decode_uri(self.text[begin:self.position], begin)
            if not prefix:
                self.error('пустое значение %TAG', begin)
            value = (handle, prefix)
        else:
            begin = self.position
            while self.ch() not in _BREAK and not (self.position >= self.length):
                if self.ch() == '#' and self.text[self.position - 1] in ' \t':
                    break
                self.position += 1
            value = tuple(self.text[begin:self.position].split())
        end = self.position
        self._line_tail('после директивы — только комментарий')
        self.tokens.append(Token(DIRECTIVE, start, end, (name, value)))

    def _separation(self, message):
        if self.ch() not in ' \t':
            self.error(message)
        while self.ch() in ' \t':
            self.position += 1

    def _line_tail(self, message):
        """Остаток строки — пробелы и необязательный комментарий до перевода строки или конца текста."""
        had_space = False
        while self.ch() in ' \t':
            self.position += 1
            had_space = True
        if self.ch() == '#':
            if not had_space:
                self.error('комментарий «#» — через пробел')
            start = self.position
            while self.position < self.length and self.text[self.position] not in _BREAK:
                self.position += 1
            self.comments.append(Comment(start, self.position, self.text[start:self.position], False))
        if self.ch() not in _BREAK and self.position < self.length:
            self.error(message)

    # --- простой скаляр ---

    def _is_plain_start(self):
        ch = self.ch()
        if ch in _BLANK or ch in '-?:,[]{}#&*!|>\'"%@`':
            if ch in '-?:':
                following = self.ch(1)
                return following not in _BLANK and not (self.flow_level and following in _FLOW_INDICATORS)
            return False
        return True

    def _fetch_plain(self):
        self._save_key()
        self.allow_simple_key = False
        start = self.position
        chunks = []
        end = start
        indent = self.indent + 1
        spaces = ''
        text = self.text
        flow = self.flow_level
        loyal = self._loyal_value()          # двоеточие в значении — текст, пока скаляр на строке ключа
        while True:
            if self.ch() == '#':
                break
            run = self.position
            while run < self.length:
                ch = text[run]
                if ch in ' \t\r\n':
                    break
                if ch == ':' and not (loyal and self.line == self.value_line):
                    following = text[run + 1] if run + 1 < self.length else _EOF
                    if following in _BLANK or (flow and following in _FLOW_INDICATORS):
                        break
                elif flow and ch in _FLOW_INDICATORS:
                    break
                run += 1
            if run == self.position:
                break
            self.allow_simple_key = False
            chunks.append(spaces)
            chunks.append(text[self.position:run])
            self.position = run
            end = run
            spaces = self._plain_spaces()
            if not spaces or self.ch() == '#' or (not flow and self.column < indent):
                break
            if flow and self.ch() in _FLOW_INDICATORS:
                break
        self.tokens.append(Token(SCALAR, start, end, ''.join(chunks), PLAIN))

    def _plain_spaces(self):
        """Пробелы внутри простого скаляра и переводы строк со свёрткой (§6.5): один перевод — пробел, n — n−1
        переводов. Маркер документа на новой строке кончает скаляр — пустая строка."""
        begin = self.position
        while self.ch() in ' \t':
            self.position += 1
        whitespace = self.text[begin:self.position]
        if self.ch() not in _BREAK:
            return whitespace
        self.take_break()
        self.allow_simple_key = True
        self.line_has_token = False
        if self.at_document_marker():
            return ''
        breaks = []
        while True:
            while self.ch() == ' ':
                self.position += 1
            if self.ch() in _BREAK:
                breaks.append(self.take_break())
                if self.at_document_marker():
                    return ''
            else:
                break
        if self.ch() == '\t':
            if not self.flow_level:
                # Таб в начале строки продолжения — отступ табом: скаляр кончился, ошибку скажет `_skip_to_token`.
                return ''
            while self.ch() in ' \t':
                self.position += 1
        return ''.join(breaks) if breaks else ' '

    # --- скаляры в кавычках ---

    def _loyal_value(self):
        """Лояльный режим и значение блочного отображения, начатое на строке своего ключа."""
        return self.lenient and not self.flow_level and self.value_line == self.line

    def _fetch_quoted(self, double):
        self._save_key()
        self.allow_simple_key = False
        start = self.position
        if self._loyal_value():
            mark = (self.position, self.line, self.line_begin)
            try:
                chunks = self._quoted_body(double, start)
                clean = self._tail_is_clean()
            except YamlError:
                clean = False
            if not clean:
                self.position, self.line, self.line_begin = mark
                return self._fetch_line_as_plain(start)
            self.json_end = self.position
            self.tokens.append(Token(SCALAR, start, self.position, ''.join(chunks), DOUBLE if double else SINGLE))
            return None
        chunks = self._quoted_body(double, start)
        self.json_end = self.position
        self.tokens.append(Token(SCALAR, start, self.position, ''.join(chunks), DOUBLE if double else SINGLE))
        return None

    def _quoted_body(self, double, start):
        """Скаляр в кавычках от открывающей до закрывающей включительно → куски значения."""
        quote = self.ch()
        self.forward()
        chunks = []
        while True:
            self._quoted_run(chunks, double, start)
            if self.ch() == quote:
                break
            self._quoted_spaces(chunks, start)
        self.forward()
        return chunks

    def _tail_is_clean(self):
        """За закрывающей кавычкой до конца строки — только пробелы и комментарий (позиция не сдвигается)."""
        run = self.position
        while run < self.length and self.text[run] in ' \t':
            run += 1
        if run >= self.length or self.text[run] in _BREAK:
            return True
        return self.text[run] == '#' and run > self.position

    def _fetch_line_as_plain(self, start):
        """Лояльный режим: остаток строки от `start` — простой скаляр как написан, до комментария (` #`)."""
        text = self.text
        run = start
        while run < self.length and text[run] not in _BREAK:
            if text[run] == '#' and run > start and text[run - 1] in ' \t':
                break
            run += 1
        end = run
        while end > start and text[end - 1] in ' \t':
            end -= 1
        self.position = end
        self.tokens.append(Token(SCALAR, start, end, text[start:end], PLAIN))

    def _quoted_run(self, chunks, double, start):
        text = self.text
        while True:
            run = self.position
            stop = '"\\' if double else "'"
            while run < self.length and text[run] not in stop and text[run] not in ' \t\r\n':
                run += 1
            if run > self.position:
                chunks.append(text[self.position:run])
                self.position = run
            ch = self.ch()
            if not double and ch == "'" and self.ch(1) == "'":
                chunks.append("'")
                self.forward(2)
            elif double and ch == '\\':
                self.forward()
                ch = self.ch()
                if ch in _ESCAPES and not (ch == _EOF and self.position >= self.length):
                    chunks.append(_ESCAPES[ch])
                    self.forward()
                elif ch in _ESCAPE_CODES:
                    chunks.append(self._escape_code(ch))
                elif ch in _BREAK:
                    self.take_break()
                    self._quoted_breaks(chunks, start)
                else:
                    self.error(f'неизвестное экранирование «\\{ch}»', self.position - 1)
            else:
                return

    def _escape_code(self, letter):
        size = _ESCAPE_CODES[letter]
        begin = self.position - 1
        digits = self.text[self.position + 1:self.position + 1 + size]
        if len(digits) != size or not all(c in _HEX for c in digits):
            self.error(f'«\\{letter}» ждёт {size} шестнадцатеричных цифр', begin)
        code = int(digits, 16)
        self.forward(size + 1)
        if 0xD800 <= code <= 0xDBFF and self.text.startswith('\\u', self.position):
            low = self.text[self.position + 2:self.position + 6]
            if len(low) == 4 and all(c in _HEX for c in low) and 0xDC00 <= int(low, 16) <= 0xDFFF:
                self.forward(6)
                return chr(0x10000 + ((code - 0xD800) << 10) + (int(low, 16) - 0xDC00))
        if 0xD800 <= code <= 0xDFFF or code > 0x10FFFF:
            self.error(f'«\\{letter}{digits}» — не символ Юникода', begin)
        return chr(code)

    def _quoted_spaces(self, chunks, start):
        begin = self.position
        while self.ch() in ' \t':
            self.position += 1
        whitespace = self.text[begin:self.position]
        ch = self.ch()
        if self.position >= self.length:
            self.error('строка в кавычках не закрыта', start)
        if ch in _BREAK:
            self.take_break()
            breaks = []
            self._quoted_breaks(breaks, start)
            chunks.extend(breaks if breaks else [' '])
        else:
            chunks.append(whitespace)

    def _quoted_breaks(self, chunks, start):
        while True:
            if self.at_document_marker():
                self.error('маркер документа внутри строки в кавычках', start)
            while self.ch() in ' \t':
                self.position += 1
            if self.ch() in _BREAK:
                chunks.append(self.take_break())
            else:
                return

    # --- блочные скаляры ---

    def _fetch_block_scalar(self, folded):
        self.allow_simple_key = True
        self._remove_key()
        start = self.position
        self.forward()
        chomp, increment = self._block_header(start)
        self._line_tail('после заголовка блока «|» / «>» — только комментарий')
        end = self.position
        self.take_break()
        self.line_has_token = False
        # Содержимое корневого блока — с отступом не меньше 1, как у libyaml (буква спеки пускает колонку 0, и тогда
        # комментарий с нулевой колонки после блока стал бы его содержимым — чужие читатели так не делают).
        minimum = max(self.indent + 1, 1)
        if increment:
            # У корня (отступ блока −1) индикатор — сам отступ содержимого, как у libyaml (по букве спеки вышло бы
            # m − 1; чужие читатели так не делают — круг «записал → прочитал» чужим ломался бы).
            indent = self.indent + increment if self.indent >= 0 else increment
            breaks = self._block_breaks(indent)
        else:
            breaks, detected = self._block_indentation(minimum, start)
            indent = max(minimum, detected)
        chunks = []
        line_break = ''
        content_end = None                   # конец последней строки содержимого: дальше — уже не скаляр
        text = self.text
        while self.column == indent and self.position < self.length and not self.at_document_marker():
            chunks.extend(breaks)
            leading_blank = self.ch() in ' \t'
            end = self.position
            while end < self.length and text[end] not in _BREAK:
                end += 1
            chunks.append(text[self.position:end])
            self.position = end
            content_end = end
            line_break = self.take_break()
            breaks = self._block_breaks(indent)
            if self.column == indent and self.position < self.length and not self.at_document_marker():
                if folded and line_break == '\n' and not leading_blank and self.ch() not in ' \t':
                    if not breaks:
                        chunks.append(' ')
                else:
                    chunks.append(line_break)
            else:
                break
        if chomp != STRIP:
            chunks.append(line_break)
        if chomp == KEEP:
            chunks.extend(breaks)
        value = ''.join(chunks)
        if content_end is not None:
            end = content_end
        if chomp == KEEP and breaks:
            # Хвостовые пустые строки `|+` — содержимое: узел кончается перед последним переводом строки хвоста.
            end = self.position
            while end > 0 and self.text[end - 1] == ' ':
                end -= 1
            end -= 2 if self.text[end - 2:end] == '\r\n' else 1
        self.tokens.append(Token(SCALAR, start, end, value, FOLDED if folded else LITERAL))

    def _block_header(self, start):
        chomp, increment = CLIP, 0
        while True:
            ch = self.ch()
            if ch in '+-' and chomp == CLIP:
                chomp = KEEP if ch == '+' else STRIP
            elif ch in '123456789' and not increment:
                increment = int(ch)
            elif ch == '0' and not increment:
                self.error('индикатор отступа блока — цифра 1–9')
            else:
                return chomp, increment
            self.forward()

    def _block_indentation(self, minimum, start):
        """Отступ содержимого по первой непустой строке (§8.1.1.1); пустые строки до неё длиннее — ошибка."""
        breaks = []
        longest = 0
        longest_at = -1
        while True:
            begin = self.position
            while self.ch() == ' ':
                self.position += 1
            if self.column > longest:
                longest, longest_at = self.column, begin
            if self.ch() in _BREAK:
                breaks.append(self.take_break())
                continue
            if self.position >= self.length:
                return breaks, max(longest, minimum)
            detected = self.column
            if self.column < minimum or self.at_document_marker():
                return breaks, max(longest, minimum)
            if longest > detected:
                self.error('пустая строка перед содержимым блока длиннее его отступа', longest_at)
            return breaks, detected

    def _block_breaks(self, indent):
        breaks = []
        while True:
            while self.column < indent and self.ch() == ' ':
                self.position += 1
            if self.ch() in _BREAK:
                breaks.append(self.take_break())
            else:
                return breaks
