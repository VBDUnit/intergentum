# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Запись структуры в TOML 1.0 — утилита ядра (чтение — `tomllib` stdlib; записи в stdlib нет).

Нужна движку правил: деревья утверждений хранятся в TOML (роли, настройки), и сохранение обязано давать текст,
который `tomllib` читает обратно в ту же структуру (круговой тест). Поддержано: таблицы, массивы таблиц,
вложенные таблицы заголовками `[путь.ключ]` / `[[путь.ключ]]`, строки (базовые, с экранированием), целые,
вещественные (включая `inf`/`nan`), булевы, дата-время, списки скаляров и смешанные списки (инлайн). Порядок
вывода детерминирован: сначала скаляры таблицы, затем подтаблицы, затем массивы таблиц — в порядке ключей
исходной структуры.
"""
import datetime
import math

_BARE = frozenset('ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-')
_ESCAPES = {'\\': '\\\\', '"': '\\"', '\b': '\\b', '\t': '\\t', '\n': '\\n', '\f': '\\f', '\r': '\\r'}


class TomlWriteError(TypeError):
    """Значение не выражается в TOML (None, байты, чужой тип, нестроковый ключ)."""


def _key(key):
    if not isinstance(key, str):
        raise TomlWriteError(f'ключ TOML — строка, получено {key!r}')
    if key and all(char in _BARE for char in key):
        return key
    return _string(key)


def _string(text):
    out = []
    for char in text:
        escaped = _ESCAPES.get(char)
        if escaped is not None:
            out.append(escaped)
        elif ord(char) < 0x20 or ord(char) == 0x7f:
            out.append(f'\\u{ord(char):04x}')
        else:
            out.append(char)
    return '"' + ''.join(out) + '"'


def _scalar(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return 'nan'
        if math.isinf(value):
            return 'inf' if value > 0 else '-inf'
        return repr(value)
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return value.isoformat()
    raise TomlWriteError(f'значение {type(value).__name__} не выражается в TOML')


def _is_table(value):
    return isinstance(value, dict)


def _is_table_array(value):
    return isinstance(value, (list, tuple)) and value and all(_is_table(item) for item in value)


def _inline(value):
    if _is_table(value):
        return '{ ' + ', '.join(f'{_key(key)} = {_inline(item)}' for key, item in value.items()) + ' }' \
            if value else '{}'
    if isinstance(value, (list, tuple)):
        return '[' + ', '.join(_inline(item) for item in value) + ']'
    return _scalar(value)


def _emit(table, path, lines):
    scalars, tables, arrays = [], [], []
    for key, value in table.items():
        if _is_table(value):
            tables.append((key, value))
        elif _is_table_array(value):
            arrays.append((key, value))
        else:
            scalars.append((key, value))
    for key, value in scalars:
        lines.append(f'{_key(key)} = {_inline(value)}')
    for key, value in tables:
        full = path + (key,)
        lines.append('')
        lines.append('[' + '.'.join(_key(part) for part in full) + ']')
        _emit(value, full, lines)
    for key, value in arrays:
        full = path + (key,)
        for item in value:
            lines.append('')
            lines.append('[[' + '.'.join(_key(part) for part in full) + ']]')
            _emit(item, full, lines)


def dumps(table):
    """Таблица (dict) → текст TOML с завершающим переводом строки."""
    if not _is_table(table):
        raise TomlWriteError(f'документ TOML — таблица, получено {type(table).__name__}')
    lines = []
    _emit(table, (), lines)
    while lines and lines[0] == '':
        lines.pop(0)
    return '\n'.join(lines) + '\n'


def format_key(key):
    """Ключ в записи TOML: голый, если позволяет алфавит, иначе в кавычках (дверь для обновления по месту)."""
    return _key(key)


def format_inline(value):
    """Значение в строчной записи TOML: скаляр, список, инлайн-таблица (дверь для обновления по месту)."""
    return _inline(value)


def dumps_at(path, value):
    """Таблица `value` (словарь) либо массив таблиц (список словарей) под путём `path` → текст TOML: заголовок пути и
    содержимое, без заголовков родителей (родители уже есть в файле или подразумеваются путём)."""
    head = '.'.join(_key(part) for part in path)
    lines = []
    if isinstance(value, (list, tuple)):
        for item in value:
            if not _is_table(item):
                raise TomlWriteError(f'{head}: элемент массива таблиц — таблица, получено {type(item).__name__}')
            if lines:
                lines.append('')
            lines.append(f'[[{head}]]')
            _emit(item, tuple(path), lines)
    elif _is_table(value):
        lines.append(f'[{head}]')
        _emit(value, tuple(path), lines)
    else:
        raise TomlWriteError(f'{head}: таблица — словарь или список словарей, получено {type(value).__name__}')
    return '\n'.join(lines) + '\n'
