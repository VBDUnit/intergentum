# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Маски имён (`*`, `?`, `[abc]`, `[a-z]`, `[!abc]`) для фильтров листингов и поиска (арх §7): сопоставление — утилита
ядра `kernel_match_wildcard_atomic` с классами (арх 040 §6.3; решение владельца 23.10 — своей копии в модуле нет).
Без регулярок: маска приходит от агента. Регистр — по флагу (у Windows и FAT32 имена регистронезависимы). Здесь —
только формат аргумента тула: список масок через `;`."""
from modules.files import state


def matches(name, pattern, case_sensitive=True):
    return state.CTX.kernel_match_wildcard_atomic(pattern, name, case_sensitive=case_sensitive, classes=True)


def any_matches(name, patterns, case_sensitive=True):
    return any(matches(name, pattern, case_sensitive) for pattern in patterns)


def split_patterns(text):
    """Список масок через `;` (арх §7: `include` у `search_files`, `filter`)."""
    return tuple(piece.strip() for piece in text.split(';') if piece.strip())
