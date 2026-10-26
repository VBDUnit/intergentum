# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Секретные поля файлов настроек модулей (ТЗ `TZ_kernel_protected_settings` §2.8; решение архитектора 26.10,
вариант (б)) — преобразования текста; хранилище и файлы — у менеджера модулей.

Поле с разметкой `type = "secret"` на диске открытым текстом не живёт: значение — в защищённых настройках модуля по
пути `(SECRETS_ROOT, <путь ключа>…)`, в файле — `""`. Наружу (текст двери, тул `read_settings`, окно gui) — маска
`"•••"` у заданного; в записи маска значит «не менять»."""
from kernel.lib.settings_markup import EMPTY_LITERAL, MASK, MASK_LITERAL, MarkupSyntaxError, replace_values, secret_leaves

__all__ = ('SECRETS_ROOT', 'MASK', 'store_path', 'secret_path', 'leaves', 'blank', 'masked', 'is_set')

#: Первое имя пути секретов в защищённых настройках модуля: свои значения модуль кладёт под другие имена.
SECRETS_ROOT = 'settings.toml'


def store_path(key_path):
    """Путь ключа в `settings.toml` → путь значения в защищённых настройках (индекс элемента — строкой)."""
    return (SECRETS_ROOT,) + tuple(str(part) for part in key_path)


def secret_path(path):
    """Путь, который модуль даёт двери секрета, → путь в защищённых настройках."""
    if not isinstance(path, tuple) or not path or not all(isinstance(part, str) and part for part in path):
        raise TypeError(f'путь секрета настроек — непустой кортеж непустых строк, получено {path!r}')
    return (SECRETS_ROOT,) + path


def leaves(text):
    """Секретные значения текста; текст — не TOML для сканера — секретов нет (TOML проверяет вызывающий)."""
    try:
        return secret_leaves(text)
    except MarkupSyntaxError:
        return ()


def blank(text, found):
    """Текст, где у каждого секрета — `""`."""
    return replace_values(text, {leaf: EMPTY_LITERAL for leaf in found if leaf.value != ''})


def masked(text, found, tree):
    """Текст для выдачи наружу: заданный (есть в дереве секретов `tree`) — маска, незаданный — `""`."""
    return replace_values(text, {leaf: MASK_LITERAL if is_set(tree, leaf.path) else EMPTY_LITERAL for leaf in found})


def is_set(tree, key_path):
    """Задан ли секрет: дерево секретов модуля (поддерево `SECRETS_ROOT` его защищённых настроек) содержит путь."""
    node = tree
    for part in key_path:
        if not isinstance(node, dict) or str(part) not in node:
            return False
        node = node[str(part)]
    return not isinstance(node, dict)
