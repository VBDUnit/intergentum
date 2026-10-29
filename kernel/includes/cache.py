# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Кеш включений — явный объект вызывающего, не скрытый глобальный (арх 040 §6.3; ТЗ 1.12 §2.3 п.2).

Владелец сам решает, когда его перестроить; по отпечаткам (размер и время изменения файла на момент чтения) он
видит, устарел ли кеш. Одним кешем могут пользоваться асинхронная сборка и синхронная подстановка из разных потоков,
поэтому внутри — RW-словарь слоя примитивов.
"""
import dataclasses
import datetime

from sync.collections_rw import ReadWriteDict


@dataclasses.dataclass(frozen=True, slots=True)
class IncludeEntry:
    """Файл включения: текст (или `None` — файла нет), кодировка, отпечаток «размер + время изменения»; `outside` —
    путь выводит из корня через символическую ссылку (файл не читался)."""

    path: str
    text: str | None
    encoding: str | None
    size: int | None
    modified: datetime.datetime | None
    outside: bool = False

    @property
    def exists(self):
        return self.text is not None


class IncludeCache:
    __slots__ = ('_entries',)

    def __init__(self):
        self._entries = ReadWriteDict('includes.cache')

    def get(self, path):
        """Запись по абсолютному очищенному пути или `None`."""
        found, entry = self._entries.try_get(path)
        return entry if found else None

    def put(self, entry):
        if not isinstance(entry, IncludeEntry):
            raise TypeError(f'запись кеша — IncludeEntry, получено {type(entry).__name__}')
        self._entries.set(entry.path, entry)

    def __contains__(self, path):
        return self._entries.contains(path)

    def __len__(self):
        return self._entries.size()

    def entries(self):
        """Снимок записей (кортеж) — для сверки отпечатков владельцем."""
        return tuple(self._entries.values_snapshot())
