# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разбор текста файла настроек по месту: где какой ключ и где лежит каждое его значение (смещения в тексте).

`tomllib` даёт значения, но не места; правка «по строкам, без перестройки файла» (комментарии и разметка целы байт в
байт) требует знать, где в тексте стоит значение. Сканер проходит текст один раз и собирает:
- **листья** — значения-скаляры с полным путём ключа (`('providers', 'main', 'token')`; элемент массива — индексом,
  элемент массива таблиц `[[…]]` — тоже индексом) и смещениями `[start, end)` в тексте;
- **цели** — строки ключей и заголовков секций по номерам строк (к ним цепляются блоки разметки `#@`);
- **строки разметки** и **пустые строки** — для сборки блоков (`blocks.py`).

Поддержан TOML 1.0 целиком в части, влияющей на места: ключи голые, в кавычках и через точку; строки обычные,
буквальные и многострочные обоих видов; массивы через несколько строк с комментариями внутри; встроенные таблицы;
заголовки `[a.b]` и `[[a.b]]` (элемент массива таблиц — индексом в пути, вложенные секции — под последним элементом).
Не TOML вовсе (обрыв строки, нет `=`) — `MarkupSyntaxError` с номером строки: снаружи это «файл не разобран».

Копия либы модуля gui `modules/gui/lib/markup` (ядро от модулей не зависит; ТЗ `TZ_kernel_protected_settings`
§2.8): правка одной — сверить с другой."""
import bisect
import dataclasses
import tomllib

__all__ = ('MarkupSyntaxError', 'Leaf', 'Target', 'Scan', 'scan')

STRING = 'string'
OTHER = 'other'
BARE = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-')


class MarkupSyntaxError(ValueError):
    """Текст — не TOML в той части, что нужна для мест: строка и причина."""

    def __init__(self, line, reason):
        super().__init__(f'строка {line}: {reason}')
        self.line = line
        self.reason = reason


@dataclasses.dataclass(frozen=True)
class Leaf:
    path: tuple
    start: int
    end: int
    raw: str
    kind: str


@dataclasses.dataclass(frozen=True)
class Target:
    """Строка-цель блока разметки: `section` (заголовок) или `key` (ключ верхнего уровня строки)."""
    kind: str
    path: tuple


@dataclasses.dataclass
class Scan:
    leaves: dict
    #: Номер строки (с нуля) → `Target`.
    targets: dict
    #: Номер строки → текст после `#@`.
    markup: dict
    #: Номера пустых строк.
    blanks: set
    #: Номера строк обычных комментариев.
    comments: set


class _Scanner:
    def __init__(self, text):
        self.s = text
        self.n = len(text)
        self.newlines = [index for index, char in enumerate(text) if char == '\n']
        self.leaves = {}
        self.targets = {}
        self.markup = {}
        self.blanks = set()
        self.comments = set()
        #: Массивы таблиц: путь заголовка без индексов → сколько элементов уже было.
        self.arrays = {}

    # --- места ---

    def line_of(self, index):
        return bisect.bisect_left(self.newlines, index)

    def fail(self, index, reason):
        raise MarkupSyntaxError(self.line_of(index) + 1, reason)

    def ws(self, i):
        while i < self.n and self.s[i] in ' \t':
            i += 1
        return i

    def trivia(self, i):
        """Пробелы, переводы строк и комментарии (внутри массива)."""
        while i < self.n:
            c = self.s[i]
            if c in ' \t\r\n':
                i += 1
            elif c == '#':
                end = self.s.find('\n', i)
                i = self.n if end < 0 else end
            else:
                break
        return i

    def line_end(self, i):
        """После значения: пробелы, комментарий — и конец строки; иначе — не TOML."""
        i = self.ws(i)
        if i < self.n and self.s[i] == '#':
            end = self.s.find('\n', i)
            return self.n if end < 0 else end
        if i < self.n and self.s[i] == '\r':
            i += 1
        if i < self.n and self.s[i] != '\n':
            self.fail(i, f'лишнее после значения: {self.s[i:i + 20]!r}')
        return i

    # --- строки ---

    def basic(self, i):
        j = i + 1
        while j < self.n:
            c = self.s[j]
            if c == '\\':
                j += 2
            elif c == '"':
                return j + 1
            elif c == '\n':
                break
            else:
                j += 1
        self.fail(i, 'строка в кавычках не закрыта')

    def literal(self, i):
        j = self.s.find("'", i + 1)
        if j < 0 or '\n' in self.s[i:j]:
            self.fail(i, 'строка в апострофах не закрыта')
        return j + 1

    def multiline(self, i, quote, escapes):
        j = i + 3
        while j < self.n:
            if escapes and self.s[j] == '\\':
                j += 2
                continue
            if self.s.startswith(quote * 3, j):
                end = j + 3
                extra = 0
                while end < self.n and self.s[end] == quote and extra < 2:     # до двух кавычек — часть содержимого
                    end += 1
                    extra += 1
                return end
            j += 1
        self.fail(i, 'многострочная строка не закрыта')

    # --- ключи ---

    def key(self, i):
        parts = []
        while True:
            i = self.ws(i)
            if i >= self.n:
                self.fail(i, 'ключ оборван')
            c = self.s[i]
            if c == '"':
                end = self.basic(i)
                parts.append(_decoded(self.s[i:end]))
            elif c == "'":
                end = self.literal(i)
                parts.append(self.s[i + 1:end - 1])
            else:
                end = i
                while end < self.n and self.s[end] in BARE:
                    end += 1
                if end == i:
                    self.fail(i, f'ожидался ключ: {self.s[i:i + 20]!r}')
                parts.append(self.s[i:end])
            i = self.ws(end)
            if i < self.n and self.s[i] == '.':
                i += 1
                continue
            return tuple(parts), i

    # --- значения ---

    def value(self, i, path):
        s = self.s
        if s.startswith('"""', i):
            end = self.multiline(i, '"', True)
            kind = STRING
        elif s.startswith("'''", i):
            end = self.multiline(i, "'", False)
            kind = STRING
        elif i < self.n and s[i] == '"':
            end = self.basic(i)
            kind = STRING
        elif i < self.n and s[i] == "'":
            end = self.literal(i)
            kind = STRING
        elif i < self.n and s[i] == '[':
            return self.array(i, path)
        elif i < self.n and s[i] == '{':
            return self.table(i, path)
        else:
            end = i
            while end < self.n and s[end] not in ',]}#\r\n':
                end += 1
            while end > i and s[end - 1] in ' \t':
                end -= 1
            if end == i:
                self.fail(i, 'нет значения')
            kind = OTHER
        self.leaves.setdefault(path, Leaf(path, i, end, s[i:end], kind))
        return end

    def array(self, i, path):
        i += 1
        index = 0
        while True:
            i = self.trivia(i)
            if i >= self.n:
                self.fail(i, 'массив не закрыт')
            if self.s[i] == ']':
                return i + 1
            i = self.trivia(self.value(i, path + (index,)))
            index += 1
            if i < self.n and self.s[i] == ',':
                i += 1
            elif i < self.n and self.s[i] == ']':
                return i + 1
            else:
                self.fail(i, 'в массиве ожидалась запятая или «]»')

    def table(self, i, path):
        i = self.ws(i + 1)
        if i < self.n and self.s[i] == '}':
            return i + 1
        while True:
            parts, i = self.key(i)
            if i >= self.n or self.s[i] != '=':
                self.fail(i, 'во встроенной таблице ожидалось «=»')
            i = self.ws(self.value(self.ws(i + 1), path + parts))
            if i < self.n and self.s[i] == ',':
                i = self.ws(i + 1)
            elif i < self.n and self.s[i] == '}':
                return i + 1
            else:
                self.fail(i, 'во встроенной таблице ожидалась запятая или «}»')

    # --- заголовки ---

    def header(self, i):
        array = self.s.startswith('[[', i)
        parts, j = self.key(i + (2 if array else 1))
        close = ']]' if array else ']'
        if not self.s.startswith(close, j):
            self.fail(j, f'заголовок секции не закрыт «{close}»')
        resolved = []
        for k, part in enumerate(parts):
            resolved.append(part)
            prefix = parts[:k + 1]
            if prefix in self.arrays and k < len(parts) - 1:
                resolved.append(self.arrays[prefix] - 1)       # вложенная секция — под последним элементом
        if array:
            index = self.arrays.get(parts, 0)
            self.arrays[parts] = index + 1
            resolved.append(index)
        return tuple(resolved), self.line_end(j + len(close))

    # --- проход ---

    def run(self):
        section = ()
        i = 0
        while i < self.n:
            line = self.line_of(i)
            j = self.ws(i)
            c = self.s[j] if j < self.n else '\n'
            if c in '\r\n':
                self.blanks.add(line)
                end = j
            elif c == '#':
                end = self.s.find('\n', j)
                end = self.n if end < 0 else end
                if self.s.startswith('#@', j):
                    self.markup[line] = self.s[j + 2:end].strip()
                else:
                    self.comments.add(line)
            elif c == '[':
                section, end = self.header(j)
                self.targets[line] = Target('section', section)
            else:
                parts, k = self.key(j)
                if k >= self.n or self.s[k] != '=':
                    self.fail(k, 'ожидалось «ключ = значение»')
                path = section + parts
                self.targets[line] = Target('key', path)
                end = self.line_end(self.value(self.ws(k + 1), path))
            i = end + 1
        return Scan(self.leaves, self.targets, self.markup, self.blanks, self.comments)


def _decoded(raw):
    """Ключ в кавычках → строка: экраны разбирает сам `tomllib` (своего разбора экранов нет)."""
    if '\\' not in raw:
        return raw[1:-1]
    try:
        return tomllib.loads(f'k = {raw}')['k']
    except tomllib.TOMLDecodeError as error:
        raise MarkupSyntaxError(0, f'ключ {raw}: {error}') from None


def scan(text):
    """Текст файла настроек → `Scan`."""
    return _Scanner(text).run()
