# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обратимая запись пути настройки для форм, команд и событий. Кавычка внутри части удваивается."""
import re

_PART = re.compile(r'(?:"((?:[^"]|"")*)"|([^."]+))(?:\.|$)')


def dotted_key(path):
    parts = []
    for value in path:
        part = str(value)
        if '.' in part or '"' in part or part != part.strip():
            part = '"' + part.replace('"', '""') + '"'
        parts.append(part)
    return '.'.join(parts)


def split_key(key):
    parts = []
    pos = 0
    while pos < len(key):
        match = _PART.match(key, pos)
        if match is None:
            raise ValueError(f'неверный путь настройки «{key}»')
        quoted, bare = match.groups()
        part = bare.strip() if quoted is None else quoted.replace('""', '"')
        if not part:
            raise ValueError(f'пустая часть пути настройки «{key}»')
        parts.append(part)
        pos = match.end()
    if not parts or key.endswith('.'):
        raise ValueError(f'пустая часть пути настройки «{key}»')
    return tuple(parts)
