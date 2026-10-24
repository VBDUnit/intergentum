# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
r"""Подстановочные шаблоны `*` и `?` — своя проверка без регулярных выражений (приложение к ТЗ 1.10 §5, §12).

Шаблон может прийти от агента (поиск тулов, поиск актов), а регулярное выражение из недоверенной строки — путь
к катастрофическому откату (арх 044 §7а); `fnmatch` строит регулярку из шаблона. Здесь — проход двумя указателями
с возвратом к последней звёздочке: линейное время по длине строки на каждую звёздочку, без рекурсии.
`*` — любая последовательность символов (в том числе пустая), `?` — ровно один символ; прочие символы —
буквально. Регистр — параметр `case_sensitive` (умолчание — важен; без учёта — `casefold` обеих строк).
Обратная косая экранирует следующий символ (`\*` — буквальная звёздочка, `\\` — буквальная косая; висячая
косая в конце — литерал). Либа одна на ядро: ею сопоставляют тулы, области актов, поиск актов и утверждение
`str.matches_wildcard`.

Классы `[abc]`, `[a-z]`, `[!a-z]` (`^` — то же, что `!`) — только с `classes=True` (маски имён файлов модулей; дверь
`kernel_match_wildcard_atomic`, арх 040 §6.3): без флага `[` — буквальный символ, и поиск тулов, актов и эффекторов
не меняется. Класс — один символ, как `?`; `]` сразу за `[` (или за `[!`) — буквальный член класса; `-` первым или
последним — буквальный; незакрытая `[` — буквальный символ. Экранирование `\` действует и внутри класса.
"""

_STAR = object()
_ANY = object()


class _Class:
    """Класс символов маски: члены — символы и пары «от–до», отрицание."""

    __slots__ = ('negate', 'singles', 'ranges')

    def __init__(self, negate, singles, ranges):
        self.negate = negate
        self.singles = frozenset(singles)
        self.ranges = tuple(ranges)

    def hits(self, char):
        found = char in self.singles or any(low <= char <= high for low, high in self.ranges)
        return found != self.negate


def _class_at(pattern, start):
    """Класс, открытый `[` на `start` → (`_Class`, индекс за `]`) либо `None` — класс не закрыт."""
    index = start + 1
    negate = index < len(pattern) and pattern[index] in '!^'
    if negate:
        index += 1
    members = []
    first = True
    while index < len(pattern):
        char = pattern[index]
        if char == ']' and not first:
            break
        if char == '\\' and index + 1 < len(pattern):
            index += 1
            char = pattern[index]
        members.append(char)
        index += 1
        first = False
    else:
        return None
    singles, ranges = [], []
    position = 0
    while position < len(members):
        if position + 2 < len(members) and members[position + 1] == '-':
            ranges.append((members[position], members[position + 2]))
            position += 3
        else:
            singles.append(members[position])
            position += 1
    return _Class(negate, singles, ranges), index + 1


def _tokens(pattern, classes=False):
    """Шаблон → кортеж: литеральный символ, `_STAR`, `_ANY` или `_Class`; подряд идущие звёздочки схлопываются."""
    out = []
    index = 0
    while index < len(pattern):
        char = pattern[index]
        index += 1
        if char == '\\':
            if index < len(pattern):
                out.append(pattern[index])
                index += 1
            else:
                out.append('\\')                       # висячая косая — литерал
        elif char == '*':
            if not out or out[-1] is not _STAR:
                out.append(_STAR)
        elif char == '?':
            out.append(_ANY)
        elif char == '[' and classes:
            found = _class_at(pattern, index - 1)
            if found is None:
                out.append(char)
            else:
                out.append(found[0])
                index = found[1]
        else:
            out.append(char)
    return tuple(out)


def _hit(token, char):
    if token is _ANY:
        return True
    if isinstance(token, _Class):
        return token.hits(char)
    return token == char


def matches(pattern, text, *, case_sensitive=True, classes=False):
    """Подходит ли `text` под `pattern` целиком; `classes` — понимать классы `[...]`."""
    if not isinstance(pattern, str) or not isinstance(text, str):
        raise TypeError('шаблон и строка — str')
    if not case_sensitive:
        pattern = pattern.casefold()
        text = text.casefold()
    tokens = _tokens(pattern, classes)
    p = t = 0
    star = -1
    mark = 0
    n, m = len(tokens), len(text)
    while t < m:
        if p < n and tokens[p] is not _STAR and _hit(tokens[p], text[t]):
            p += 1
            t += 1
        elif p < n and tokens[p] is _STAR:
            star = p
            mark = t
            p += 1
        elif star >= 0:
            p = star + 1
            mark += 1
            t = mark
        else:
            return False
    while p < n and tokens[p] is _STAR:
        p += 1
    return p == n


def matches_any(patterns, text):
    """Подходит ли строка хотя бы под один шаблон кортежа (объединение по «или»)."""
    return any(matches(pattern, text) for pattern in patterns)


def check_patterns(patterns):
    """Проверить кортеж шаблонов: непустые строки; вернуть кортеж."""
    out = tuple(patterns)
    for pattern in out:
        if not isinstance(pattern, str) or not pattern:
            raise ValueError(f'шаблон — непустая строка, получено {pattern!r}')
    return out
