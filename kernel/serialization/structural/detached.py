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
from kernel.serialization.structural.kinds import FILE_OWN, DeferredPayload, FileReference
from kernel.serialization.structural.registry import DetachedBodyAbsentError, DetachedBodyChangedError


class FileBody:
    """Тело чанка в файле по ссылке: размер и расположение известны без ввода-вывода; чтение — асинхронно, а при
    `sync_reads` (процесс-воркер пула, вердикт 1.11г) и синхронной попыткой: мешать здесь некому."""

    __slots__ = ('_reference', '_sync_reads')

    def __init__(self, reference, sync_reads=False):
        if not isinstance(reference, FileReference):
            raise TypeError(f'источник тела в файле строится из FileReference, получено {type(reference).__name__}')
        self._reference = reference
        self._sync_reads = bool(sync_reads)

    @property
    def sync_reads(self):
        return self._sync_reads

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

    def try_read_sync(self, offset, size, name):
        """Синхронная попытка: в процессе-воркере — байты (то же чтение, что асинхронное), иначе `None`."""
        return self._read(offset, size, name) if self._sync_reads else None

    async def read_async(self, offset, size, name):
        return self._read(offset, size, name)

    def _read(self, offset, size, name):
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


class AbsentBody:
    """Тело, которого в передаче нет (запись тела формы `deferred`, заход 1.15б): размер и расположение — из нагрузки,
    любое чтение — `DetachedBodyAbsentError` со знаком тела и причиной. Сторона без ядра читает кадр снимка как
    данные; байты отложенного тела лежат у владельца кадра (файлом по знаку, у живого чанка) — не здесь."""

    __slots__ = ('_payload',)

    def __init__(self, payload):
        if not isinstance(payload, DeferredPayload):
            raise TypeError(f'отсутствующее тело строится из DeferredPayload, получено {type(payload).__name__}')
        self._payload = payload

    @property
    def payload(self):
        return self._payload

    @property
    def size(self):
        return self._payload.size

    @property
    def location(self):
        payload = self._payload
        return BodyLocation(payload.placement, payload.size, payload.path, payload.fingerprint, payload.hashes,
                            payload.hash_chunk_size)

    def try_read_sync(self, offset, size, name):
        """Диапазон внутри привезённой шапки — байты; иначе «не в ОЗУ» (`None`), как у холодного тела за шапкой."""
        head = self._payload.head
        if head is not None and 0 <= offset and offset + size <= len(head):
            return head[offset:offset + size]
        return None

    async def read_async(self, offset, size, name):
        found = self.try_read_sync(offset, size, name)
        if found is not None:
            return found
        payload = self._payload
        raise DetachedBodyAbsentError(f'тело чанка {name} в передаче отсутствует: отложено снимком (знак {payload.token}, '
                                      f'{payload.size} байт, причина «{payload.reason}») — байты у владельца кадра')
