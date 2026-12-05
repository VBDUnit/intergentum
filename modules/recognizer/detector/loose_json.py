# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Терпимый разбор JSON, который пишет модель (ТЗ 2.3 §2.6б).

Чинит только перечисленное — каждая починка записывается дефектом: висячие запятые, Python-литералы (`True`,
`False`, `None`, одинарные кавычки, ключи без кавычек — один вид дефекта, они идут вместе), комментарии, настоящий
перевод строки внутри строки, неизвестный экран, незакрытые скобки после законченных значений. Не чинит никогда:
обрыв внутри строки (`FAIL_TRUNCATED` — «долеченный» вызов нёс бы половину файла), пропущенные запятые между
значениями, мусор вместо значения. Разбор без единого дефекта — строгий JSON. Бюджет — шаги, глубина — потолок."""
from modules.recognizer.detector.model import (BAD_ESCAPE, CLOSED_BRACKETS, COMMENTS, CONTROL_IN_STRING, FAIL_NESTING,
                                               FAIL_SYNTAX, FAIL_TRUNCATED, PYTHON_LITERALS, TRAILING_COMMA, Defect,
                                               ParseFailure)

_WHITESPACE = ' \t\r\n'
_ESCAPES = {'"': '"', '\\': '\\', '/': '/', 'b': '\b', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t', "'": "'"}
_LITERALS = (('true', True, False), ('false', False, False), ('null', None, False),
             ('True', True, True), ('False', False, True), ('None', None, True))
_BARE_START = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_$')
_BARE_BODY = _BARE_START | frozenset('0123456789-')
_NUMBER = frozenset('0123456789+-.eE')


def parse(text, start, budget, max_nesting):
    """Разобрать одно значение с позиции `start` → `(значение, конец, дефекты)`; `конец` — позиция сразу за ним."""
    parser = _Parser(text, budget, max_nesting)
    value, end = parser.value(start, 0)
    return value, end, tuple(parser.defects)


class _Parser:
    __slots__ = ('text', 'budget', 'max_nesting', 'defects', '_kinds')

    def __init__(self, text, budget, max_nesting):
        self.text = text
        self.budget = budget
        self.max_nesting = max_nesting
        self.defects = []
        self._kinds = set()

    def defect(self, kind, detail=''):
        if kind not in self._kinds:
            self._kinds.add(kind)
            self.defects.append(Defect(kind, detail))

    def skip(self, i):
        """Пробелы и комментарии; возвращает первую значимую позицию."""
        text = self.text
        while i < len(text):
            self.budget.charge()
            ch = text[i]
            if ch in _WHITESPACE:
                i += 1
            elif text.startswith('//', i):
                end = text.find('\n', i)
                i = len(text) if end < 0 else end + 1
                self.defect(COMMENTS)
            elif text.startswith('/*', i):
                end = text.find('*/', i + 2)
                if end < 0:
                    raise ParseFailure(FAIL_SYNTAX, 'незакрытый комментарий')
                i = end + 2
                self.defect(COMMENTS)
            else:
                break
        return i

    def value(self, i, depth):
        if depth > self.max_nesting:
            raise ParseFailure(FAIL_NESTING)
        i = self.skip(i)
        text = self.text
        if i >= len(text):
            raise ParseFailure(FAIL_TRUNCATED, 'значение оборвано')
        ch = text[i]
        if ch == '{':
            return self.object(i + 1, depth + 1)
        if ch == '[':
            return self.array(i + 1, depth + 1)
        if ch in '"\'':
            return self.string(i)
        if ch in '-0123456789':
            return self.number(i)
        for word, value, pythonic in _LITERALS:
            if text.startswith(word, i) and not _bare_continues(text, i + len(word)):
                if pythonic:
                    self.defect(PYTHON_LITERALS, word)
                return value, i + len(word)
        raise ParseFailure(FAIL_SYNTAX, f'не значение в позиции {i}')

    def _close_after_value(self, i, closer):
        """Конец текста после законченного значения — незакрытая скобка: закрыть с дефектом."""
        if i >= len(self.text):
            self.defect(CLOSED_BRACKETS, closer)
            return True
        return False

    def object(self, i, depth):
        result = {}
        text = self.text
        i = self.skip(i)
        if i < len(text) and text[i] == '}':
            return result, i + 1
        while True:
            i = self.skip(i)
            if i >= len(text):
                raise ParseFailure(FAIL_TRUNCATED, 'объект оборван до ключа')
            key, i = self.key(i)
            i = self.skip(i)
            if i >= len(text):
                raise ParseFailure(FAIL_TRUNCATED, 'после ключа')
            if text[i] != ':':
                raise ParseFailure(FAIL_SYNTAX, f'нет «:» после ключа {key!r}')
            value, i = self.value(i + 1, depth)
            result[key] = value
            i = self.skip(i)
            if self._close_after_value(i, '}'):
                return result, i
            if text[i] == ',':
                i = self.skip(i + 1)
                if i < len(text) and text[i] == '}':
                    self.defect(TRAILING_COMMA)
                    return result, i + 1
                continue
            if text[i] == '}':
                return result, i + 1
            raise ParseFailure(FAIL_SYNTAX, f'нет запятой между членами объекта в позиции {i}')

    def array(self, i, depth):
        result = []
        text = self.text
        i = self.skip(i)
        if i < len(text) and text[i] == ']':
            return result, i + 1
        while True:
            value, i = self.value(i, depth)
            result.append(value)
            i = self.skip(i)
            if self._close_after_value(i, ']'):
                return result, i
            if text[i] == ',':
                i = self.skip(i + 1)
                if i < len(text) and text[i] == ']':
                    self.defect(TRAILING_COMMA)
                    return result, i + 1
                continue
            if text[i] == ']':
                return result, i + 1
            raise ParseFailure(FAIL_SYNTAX, f'нет запятой между элементами массива в позиции {i}')

    def key(self, i):
        text = self.text
        if text[i] in '"\'':
            return self.string(i)
        if text[i] in _BARE_START:
            j = i
            while j < len(text) and text[j] in _BARE_BODY:
                self.budget.charge()
                j += 1
            self.defect(PYTHON_LITERALS, 'ключ без кавычек')
            return text[i:j], j
        raise ParseFailure(FAIL_SYNTAX, f'не ключ в позиции {i}')

    def string(self, i):
        text = self.text
        quote = text[i]
        if quote == "'":
            self.defect(PYTHON_LITERALS, 'одинарные кавычки')
        parts = []
        i += 1
        run = i
        while True:
            if i >= len(text):
                raise ParseFailure(FAIL_TRUNCATED, 'строка оборвана')
            self.budget.charge()
            ch = text[i]
            if ch == quote:
                parts.append(text[run:i])
                return ''.join(parts), i + 1
            if ch == '\\':
                parts.append(text[run:i])
                if i + 1 >= len(text):
                    raise ParseFailure(FAIL_TRUNCATED, 'экран оборван')
                code = text[i + 1]
                if code == 'u':
                    char, i = _unicode_escape(text, i)
                    parts.append(char)
                elif code in _ESCAPES:
                    parts.append(_ESCAPES[code])
                    i += 2
                else:
                    self.defect(BAD_ESCAPE, '\\' + code)
                    parts.append('\\' + code)
                    i += 2
                run = i
                continue
            if ch == '\n' or ch == '\r' or ch == '\t':
                self.defect(CONTROL_IN_STRING)
            i += 1

    def number(self, i):
        text = self.text
        j = i
        while j < len(text) and text[j] in _NUMBER:
            self.budget.charge()
            j += 1
        raw = text[i:j]
        try:
            return (int(raw) if raw.lstrip('-').isdigit() else float(raw)), j
        except ValueError:
            raise ParseFailure(FAIL_SYNTAX, f'не число {raw!r}') from None


def _unicode_escape(text, start):
    """JSON кодирует символы за пределами BMP парой UTF-16, в тексте чанка это один символ."""
    def unit(pos):
        digits = text[pos + 2:pos + 6]
        if len(digits) < 4:
            raise ParseFailure(FAIL_TRUNCATED, 'экран \\u оборван')
        if any(ch not in '0123456789abcdefABCDEF' for ch in digits):
            raise ParseFailure(FAIL_SYNTAX, 'неверный экран Unicode')
        return int(digits, 16)

    first = unit(start)
    end = start + 6
    if 0xD800 <= first <= 0xDBFF and text.startswith('\\u', end):
        second = unit(end)
        if 0xDC00 <= second <= 0xDFFF:
            return chr(0x10000 + ((first - 0xD800) << 10) + second - 0xDC00), end + 6
    if 0xD800 <= first <= 0xDFFF:
        raise ParseFailure(FAIL_SYNTAX, 'непарный суррогат Unicode')
    return chr(first), end


def _bare_continues(text, i):
    return i < len(text) and text[i] in _BARE_BODY


def balanced_end(text, start, budget, max_nesting):
    """Конец сбалансированного `{…}` / `[…]` с позиции `start` с учётом строк и экранов → позиция за ним; оборвано —
    `None`. Автомат «в строке / вне / после `\\`» — скобки внутри строк не считаются."""
    openers = {'{': '}', '[': ']'}
    stack = []
    quote = None
    i = start
    while i < len(text):
        budget.charge()
        ch = text[i]
        if quote is not None:
            if ch == '\\':
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in '"\'':
            quote = ch
        elif ch in openers:
            stack.append(openers[ch])
            if len(stack) > max_nesting:
                raise ParseFailure(FAIL_NESTING)
        elif ch in '}]':
            if not stack or stack[-1] != ch:
                return None
            stack.pop()
            if not stack:
                return i + 1
        i += 1
    return None


_DUMP_ESCAPES = {'"': '\\"', '\\': '\\\\', '\n': '\\n', '\r': '\\r', '\t': '\\t', '\b': '\\b', '\f': '\\f'}


def dump(value):
    """Структура, разобранная из вызова модели, обратно в текст той же записью (вердикт Р25: структурное значение
    аргумента — в текст без штрафа). Только то, что даёт `parse`: словари, списки, строки, числа, логика, `None`."""
    if value is None:
        return 'null'
    if value is True:
        return 'true'
    if value is False:
        return 'false'
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return '"' + ''.join(_DUMP_ESCAPES.get(ch, ch if ch >= ' ' else f'\\u{ord(ch):04x}') for ch in value) + '"'
    if isinstance(value, (list, tuple)):
        return '[' + ', '.join(dump(item) for item in value) + ']'
    if isinstance(value, dict):
        return '{' + ', '.join(f'{dump(str(key))}: {dump(item)}' for key, item in value.items()) + '}'
    raise TypeError(f'значение вызова вида {type(value).__name__} в текст не переводится')
