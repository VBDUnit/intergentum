# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подстановочные шаблоны `*` и `?` — своя проверка без регулярных выражений (приложение к ТЗ 1.10 §5, §12).

Шаблон может прийти от агента (поиск тулов, поиск актов), а регулярное выражение из недоверенной строки — путь
к катастрофическому откату (арх 044 §7а); `fnmatch` строит регулярку из шаблона. Здесь — проход двумя указателями
с возвратом к последней звёздочке: линейное время по длине строки на каждую звёздочку, без рекурсии.
`*` — любая последовательность символов (в том числе пустая), `?` — ровно один символ; прочие символы —
буквально. Сравнение — как есть; casefold делает вызывающий, если нужен.
"""


def matches(pattern, text):
    """Подходит ли `text` под `pattern` целиком."""
    if not isinstance(pattern, str) or not isinstance(text, str):
        raise TypeError('шаблон и строка — str')
    p = t = 0
    star = -1
    mark = 0
    n, m = len(pattern), len(text)
    while t < m:
        if p < n and (pattern[p] == '?' or pattern[p] == text[t]):
            p += 1
            t += 1
        elif p < n and pattern[p] == '*':
            star = p
            mark = t
            p += 1
        elif star >= 0:
            p = star + 1
            mark += 1
            t = mark
        else:
            return False
    while p < n and pattern[p] == '*':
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
