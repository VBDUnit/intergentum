# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки YAML ядра: каждая — с местом (строка и позиция с единицы) и ступенью конвейера, на которой случилась."""

__all__ = ('YamlError', 'YamlLimitError', 'KINDS')

#: Ступени конвейера (спека YAML 1.2.2 гл. 3) и потолки.
KINDS = ('read', 'scan', 'parse', 'compose', 'construct', 'represent', 'emit', 'limit', 'document')


class YamlError(ValueError):
    """Текст не YAML (или вне профиля) либо значение не выражается; `line`, `column` — с единицы (0 — места нет:
    ошибка записи значения), `kind` — ступень из `KINDS`, `reason` — текст без места."""

    def __init__(self, message, line, column=1, kind='parse'):
        if kind not in KINDS:
            raise ValueError(f'вид ошибки YAML {kind!r} вне {KINDS}')
        super().__init__(f'строка {line}, позиция {column}: {message}' if line else message)
        self.reason = message
        self.line = line
        self.column = column
        self.kind = kind


class YamlLimitError(YamlError):
    """Потолок (размер, глубина, раскрытие ссылок, длина ключа) — отказ до работы, без усечений."""

    def __init__(self, message, line=0, column=1):
        super().__init__(message, line, column, 'limit')
