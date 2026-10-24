# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Адрес тома, который обёртка затеняющего `fs.*`-акта передаёт телу (арх files §12, ветка 2): «эта операция — на
виртуальном томе таком-то, путь внутри тома такой-то».

Тело получает аргументы по паспорту акта ядра (путь — строка), поэтому адрес — строка особого вида:
`NUL vdisk NUL <операция> NUL <имя тома в либе> NUL <путь внутри тома>`. Нулевой байт в настоящем пути невозможен
(очистка пути ядра его отвергает), так что адрес никогда не совпадёт с путём и разбирается однозначно. Чистый код без
мира: им пользуются обе стороны — обёртка (`router.py`) и тело (`acts/vdisk.py`)."""

MARK = '\0vdisk\0'
SEPARATOR = '\0'


def encode(operation, volume, inner):
    return f'{MARK}{operation}{SEPARATOR}{volume}{SEPARATOR}{inner}'


def decode(value):
    """Адрес → `(операция, том, путь внутри)` либо `None` — это не адрес тома (обычный путь)."""
    if not isinstance(value, str) or not value.startswith(MARK):
        return None
    operation, volume, inner = value[len(MARK):].split(SEPARATOR, 2)
    return operation, volume, inner
