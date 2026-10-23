# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Маски имён (`*`, `?`, `[abc]`, `[a-z]`, `[!abc]`) для фильтров листингов и поиска (арх §7) — без регулярок:
маска приходит от агента, а `re` в системе — только для статичных шаблонов из кода (`fnmatch` строит регулярку из
маски). Сопоставление — жадное с откатом к последней звёздочке: линейно по длине имени на маску без классов,
катастрофического перебора нет. Регистр — по флагу (у Windows и FAT32 имена регистронезависимы)."""


def _class_end(pattern, start):
    """Индекс за `]` класса, открытого на `start`, или `None` — класс не закрыт (тогда `[` — обычный знак)."""
    index = start + 1
    if index < len(pattern) and pattern[index] in '!^':
        index += 1
    if index < len(pattern) and pattern[index] == ']':
        index += 1
    while index < len(pattern) and pattern[index] != ']':
        index += 1
    return index + 1 if index < len(pattern) else None


def _in_class(char, body):
    negate = body[:1] in ('!', '^')
    if negate:
        body = body[1:]
    found = False
    index = 0
    while index < len(body):
        if index + 2 < len(body) and body[index + 1] == '-':
            if body[index] <= char <= body[index + 2]:
                found = True
            index += 3
        else:
            if body[index] == char:
                found = True
            index += 1
    return found != negate


def _one(pattern, position, char):
    """Сопоставить один знак имени с элементом маски на `position` → (совпал, позиция следующего элемента)."""
    token = pattern[position]
    if token == '?':
        return True, position + 1
    if token == '[':
        end = _class_end(pattern, position)
        if end is not None:
            return _in_class(char, pattern[position + 1:end - 1]), end
    return token == char, position + 1


def matches(name, pattern, case_sensitive=True):
    if not case_sensitive:
        name, pattern = name.casefold(), pattern.casefold()
    position = 0
    index = 0
    star = None             # (позиция маски за звёздочкой, позиция имени, с которой звёздочка начала есть)
    while index < len(name):
        if position < len(pattern) and pattern[position] == '*':
            star = (position + 1, index)
            position += 1
            continue
        if position < len(pattern):
            ok, following = _one(pattern, position, name[index])
            if ok:
                position, index = following, index + 1
                continue
        if star is None:
            return False
        position, index = star[0], star[1] + 1
        star = (star[0], star[1] + 1)
    while position < len(pattern) and pattern[position] == '*':
        position += 1
    return position == len(pattern)


def any_matches(name, patterns, case_sensitive=True):
    return any(matches(name, pattern, case_sensitive) for pattern in patterns)


def split_patterns(text):
    """Список масок через `;` (арх §7: `content_ext`, `filter`)."""
    return tuple(piece.strip() for piece in text.split(';') if piece.strip())
