# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Источник тела в файле для СТОРОНЫ БЕЗ ЯДРА (воркер пула; заход 1.11а, `design_structural_serialization.md` §3.7).

Здесь нет ядра, менеджера блоков и актов — файл по ссылке читается напрямую. Это единственное место слоя, где
есть ввод-вывод мимо актов, и оно узаконено как сторона вне ядра (белый список концепта 041 — правка архитектора
по ТЗ 1.11а §4 п.3; линтер — исключение области по этому файлу). Правила чтения — как у менеджера блоков
(арх 010 §4–§5): отпечаток сверяется с привезённым ДО чтения и с собой ПОСЛЕ, хеши задетых кусочков — по таблице;
расхождение — `DetachedBodyChangedError` с видимым именем чанка. Флаг «ошибочный» здесь не ставится: он
принадлежит менеджеру блоков родителя, сторона без ядра лишь возвращает ошибку.
"""
import os

from kernel.blocks.model import PLACEMENT_FOREIGN_FILE, PLACEMENT_OWN_FILE, BodyLocation
from kernel.blocks.policy import chunk_span, crc_of
from kernel.serialization.structural.kinds import FILE_OWN, FileReference
from kernel.serialization.structural.registry import DetachedBodyChangedError


class FileBody:
    """Тело чанка в файле по ссылке: размер и расположение известны без ввода-вывода, чтение — асинхронно."""

    __slots__ = ('_reference',)

    def __init__(self, reference):
        if not isinstance(reference, FileReference):
            raise TypeError(f'источник тела в файле строится из FileReference, получено {type(reference).__name__}')
        self._reference = reference

    @property
    def reference(self):
        return self._reference

    @property
    def size(self):
        return self._reference.size

    @property
    def location(self):
        reference = self._reference
        placement = PLACEMENT_OWN_FILE if reference.kind == FILE_OWN else PLACEMENT_FOREIGN_FILE
        return BodyLocation(placement, reference.size, reference.path, (reference.size, reference.mtime_ns),
                            reference.hashes, reference.hash_chunk_size)

    def _fingerprint(self, name):
        try:
            stat = os.stat(self._reference.path)
        except FileNotFoundError:
            raise DetachedBodyChangedError(f'тело чанка {name} отсутствует: файла {self._reference.path} нет') from None
        return stat.st_size, stat.st_mtime_ns

    async def read_async(self, offset, size, name):
        """Диапазон тела: отпечаток до и после, хеши задетых кусочков; любое расхождение — ошибка, не байты.
        Ввод-вывод здесь блокирующий намеренно: на стороне без ядра один исполнитель и нет цикла, который можно
        было бы задушить."""
        reference = self._reference
        before = self._fingerprint(name)
        if before != (reference.size, reference.mtime_ns):
            raise DetachedBodyChangedError(f'тело чанка {name} изменено до чтения: отпечаток файла {reference.path} '
                                           f'{before} вместо {(reference.size, reference.mtime_ns)}')
        if reference.hashes is not None:
            start, length, first = chunk_span(offset, size, reference.hash_chunk_size, reference.size)
        else:
            start, length, first = offset, size, 0
        with open(reference.path, 'rb') as f:
            f.seek(start)
            data = f.read(length)
        if len(data) != length:
            raise DetachedBodyChangedError(f'тело чанка {name} усечено: файл {reference.path} дал {len(data)} байт из {length}')
        if reference.hashes is not None:
            view = memoryview(data)
            for index, piece_start in enumerate(range(0, length, reference.hash_chunk_size), first):
                piece = view[piece_start:piece_start + reference.hash_chunk_size]
                if index >= len(reference.hashes) or crc_of(piece) != reference.hashes[index]:
                    raise DetachedBodyChangedError(f'тело чанка {name}: хеш куска {index} файла {reference.path} не совпал')
        after = self._fingerprint(name)
        if after != before:
            raise DetachedBodyChangedError(f'тело чанка {name} изменено во время чтения: отпечаток файла '
                                           f'{reference.path} {after} вместо {before}')
        skip = offset - start
        return memoryview(data)[skip:skip + size]
