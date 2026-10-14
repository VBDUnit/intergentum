# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Бинарный чанк СТОРОНЫ БЕЗ ЯДРА (ТЗ 1.15ж, пакет 6.11; вердикт 8.4: отвязанный чанк — вещь вакуума).

Живёт там, где ядра нет: процесс-воркер пула, структурный декодер без ядра, тесты стороны без ядра. Внутри — ни
актов, ни замков ядра, ни дверей `kernel_*`: тело — байты в памяти или источник в файле (`FileBody` из
`detached.py`). Поверхность чтения та же, что у чанка ядра (`try_read`, `try_read_all`, `read_async`), — тела
эффекторов читают оба одинаково. Модуль отдельный от `detached.py`, потому что виды структурного слоя (`kinds.py`)
узнают этот класс, а `detached.py` сам опирается на виды.
"""
from kernel.blocks.hold import BodyHold
from kernel.blocks.model import COLD, HOT, PLACEMENT_IN_MEMORY, BodyLocation, TemperatureOutcome
from kernel.entities.chunks import BINARY_EXTENSION, BODY_TOKEN_DETACHED, Chunk, _BodyReading
from sync.base import LEVEL_META
from sync.collections_concurrent import ConcurrentDict


class DetachedBinaryChunk(_BodyReading, Chunk):
    """Бинарный чанк СТОРОНЫ БЕЗ ЯДРА (воркер пула; заход 1.11а, `design_structural_serialization.md` §3.7):
    та же поверхность, что у `BinaryChunk`, но менеджера блоков нет. Тело — либо байты в памяти (чанк «горячий»,
    синхронное чтение отдаёт срез), либо источник в файле (объект с `size`, `location`, `try_read_sync(offset, size,
    name)` и `read_async(offset, size, name)`; чанк «холодный»: синхронная попытка — `None`, как у холодного, но в
    процессе-воркере пула источник читает файл и синхронно; чтение — асинхронно с проверкой отпечатка). Флага «ошибочный» у него нет: флаг принадлежит менеджеру блоков родителя — сторона без ядра
    возвращает ошибку чтения, а не ставит флаг. Температурой управлять некому — просьбы честно отказывают."""

    __slots__ = ('_body', '_caches')

    def __init__(self, body, *, type_hint=None, extension=BINARY_EXTENSION, identifier=None):
        if isinstance(body, (bytearray, memoryview)):
            body = bytes(body)
        elif not isinstance(body, bytes) and not (hasattr(body, 'size') and hasattr(body, 'location') and hasattr(body, 'try_read_sync')
                                                  and hasattr(body, 'read_async')):
            raise TypeError('тело чанка стороны без ядра — bytes либо источник тела в файле '
                            '(size, location, try_read_sync, read_async)')
        object.__setattr__(self, '_body', body)
        object.__setattr__(self, '_caches', None)
        super().__init__(type_hint=type_hint, extension=extension, identifier=identifier)

    @property
    def size(self):
        body = self._body
        return len(body) if isinstance(body, bytes) else body.size

    @property
    def temperature(self):
        return HOT if isinstance(self._body, bytes) else COLD

    @property
    def is_corrupted(self):
        return False

    @property
    def corruption_reason(self):
        return None

    @property
    def body_token(self):
        return (BODY_TOKEN_DETACHED, id(self._body))

    @property
    def caches(self):
        caches = self._caches
        if caches is None:
            caches = ConcurrentDict(f'chunk-caches@{id(self):x}', level=LEVEL_META)
            object.__setattr__(self, '_caches', caches)
        return caches

    def _check_range(self, offset, size):
        if (not isinstance(offset, int) or not isinstance(size, int) or isinstance(offset, bool)
                or isinstance(size, bool)):
            raise ValueError(f'смещение и размер — целые, получено {offset!r}, {size!r}')
        if offset < 0 or size < 0 or offset + size > self.size:
            raise ValueError(f'диапазон {offset}+{size} вне чанка {self.diagnostic_name} размером {self.size}')

    def try_read(self, offset, size):
        """Байты из памяти; тело в файле — `None` (как у холодного чанка), а в процессе-воркере пула источник читает
        файл и синхронно (вердикт 1.11г): там попытка удаётся всегда."""
        self._check_range(offset, size)
        body = self._body
        if isinstance(body, bytes):
            return memoryview(body)[offset:offset + size]
        return body.try_read_sync(offset, size, self.diagnostic_name)

    async def read_async(self, offset, size):
        self._check_range(offset, size)
        body = self._body
        if isinstance(body, bytes):
            return memoryview(body)[offset:offset + size]
        return await body.read_async(offset, size, self.diagnostic_name)

    def body_location_atomic(self):
        body = self._body
        if isinstance(body, bytes):
            return BodyLocation(PLACEMENT_IN_MEMORY, len(body), None, None, None, None)
        return body.location

    def hold_body_atomic(self):
        """Та же поверхность, что у чанка ядра; держать файл на стороне без ядра некому — скоуп без действия."""
        return BodyHold.inert(self.body_location_atomic())

    async def request_cool_async(self):
        return TemperatureOutcome(False, False, 'чанк стороны без ядра: температурой управлять некому')

    async def request_warm_async(self):
        return TemperatureOutcome(False, False, 'чанк стороны без ядра: температурой управлять некому')

    def debug_snapshot_non_atomic(self):
        return {'id': str(self._id) if self._id is not None else None, 'extension': self._extension,
                'type_hint': self._type_hint, 'placement': self.body_location_atomic().placement, 'size': self.size}
