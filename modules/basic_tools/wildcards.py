# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
r"""Копия либы ядра `kernel/lib/wildcards.py` для модуля базовых тулов (либы ядра модулю недоступны, арх 040 §6.3).

Подстановочные шаблоны `*` и `?` — своя проверка без регулярных выражений (приложение к ТЗ 1.10 §5, §12).

Шаблон может прийти от агента (поиск тулов, поиск актов), а регулярное выражение из недоверенной строки — путь
к катастрофическому откату (арх 044 §7а); `fnmatch` строит регулярку из шаблона. Здесь — проход двумя указателями
с возвратом к последней звёздочке: линейное время по длине строки на каждую звёздочку, без рекурсии.
`*` — любая последовательность символов (в том числе пустая), `?` — ровно один символ; прочие символы —
буквально. Регистр — параметр `case_sensitive` (умолчание — важен; без учёта — `casefold` обеих строк).
Обратная косая экранирует следующий символ (`\*` — буквальная звёздочка, `\\` — буквальная косая; висячая
косая в конце — литерал). Либа одна на ядро: ею сопоставляют тулы, области актов, поиск актов и утверждение
`str.matches_wildcard`.
"""

_STAR = object()
_ANY = object()


def _tokens(pattern):
    """Шаблон → кортеж: литеральный символ, `_STAR` или `_ANY`; подряд идущие звёздочки схлопываются."""
    out = []
    escaped = False
    for char in pattern:
        if escaped:
            out.append(char)
            escaped = False
        elif char == '\\':
            escaped = True
        elif char == '*':
            if not out or out[-1] is not _STAR:
                out.append(_STAR)
        elif char == '?':
            out.append(_ANY)
        else:
            out.append(char)
    if escaped:
        out.append('\\')
    return tuple(out)


def matches(pattern, text, *, case_sensitive=True):
    """Подходит ли `text` под `pattern` целиком."""
    if not isinstance(pattern, str) or not isinstance(text, str):
        raise TypeError('шаблон и строка — str')
    if not case_sensitive:
        pattern = pattern.casefold()
        text = text.casefold()
    tokens = _tokens(pattern)
    p = t = 0
    star = -1
    mark = 0
    n, m = len(tokens), len(text)
    while t < m:
        if p < n and tokens[p] is not _STAR and (tokens[p] is _ANY or tokens[p] == text[t]):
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
