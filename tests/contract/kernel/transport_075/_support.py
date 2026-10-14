# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов транспорта (ТЗ 1.11б §4; записка `design_transport.md`).

Ядро — то же, что у тестов структурного слоя (маленькая шапка блока и порог вечной холодности, своп во временном
каталоге). Пара каналов в памяти (`memory_channel_pair`) даёт приёмопередатчику собеседника без процесса: что
одна сторона записала, другая читает порциями; конец потока — закрытием стороны записи. Каждая запись
запоминается отдельной порцией, чтобы тест видел, не перемешались ли единицы при одновременной отправке.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import collections
import datetime

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.serialization.structural import (KernelUnpackContext, DetachedUnpackContext,
                                             RECIPIENT_PROCESS_WITH_KERNEL, RECIPIENT_PROCESS_WITHOUT_KERNEL)
from kernel.transport import (NativeTransportProtocol, TextTransportProtocol, Transceiver, TransportChannel)
from tests.contract.kernel.structural_serialization._support import (COLD_SIZE, LINK_SIZE, StructuralAsyncContractCase,
                                                                     StructuralContractCase, as_module, modes, payload)

__all__ = ['COLD_SIZE', 'LINK_SIZE', 'as_module', 'modes', 'payload', 'QUANTUM', 'WHEN', 'memory_channel_pair',
           'MemoryChannel', 'text_only', 'TransportContractCase', 'TransportAsyncContractCase']

#: Квант ожиданий в тестах — короткий, чтобы тесты не спали.
QUANTUM = 0.02
#: Фиксированное время сообщений в тестах.
WHEN = datetime.datetime(2026, 9, 25, 12, 30, 15, 123456, tzinfo=datetime.timezone.utc)


class MemoryChannel(TransportChannel):
    """Одна сторона пары в памяти: пишет в очередь собеседника, читает из своей."""

    def __init__(self, name, quantum=QUANTUM):
        self._name = name
        self._quantum = quantum
        self._inbox = collections.deque()
        self._peer = None
        self._open = True
        self._write_closed = False
        self._peer_write_closed = False
        #: Каждая запись — отдельной порцией: по журналу видно, что единицы не перемешались.
        self.written = []

    def _bind(self, peer):
        self._peer = peer

    @property
    def is_open(self):
        return self._open

    async def push_bytes_async(self, data):
        if not self._open or self._write_closed:
            from kernel.transport import TransportClosedError
            raise TransportClosedError('closed', f'канал {self._name} закрыт для записи')
        data = bytes(data)
        self.written.append(data)
        self._peer._inbox.append(data)

    async def pop_bytes_async(self):
        if self._inbox:
            return self._inbox.popleft()
        if not self._open or self._peer_write_closed:
            return None
        await asyncio.sleep(self._quantum)
        if self._inbox:
            return self._inbox.popleft()
        return b'' if self._open and not self._peer_write_closed else None

    async def close_write_async(self):
        self._write_closed = True
        if self._peer is not None:
            self._peer._peer_write_closed = True

    async def close_async(self):
        await self.close_write_async()
        self._open = False


def memory_channel_pair(quantum=QUANTUM):
    """Два связанных канала: что записано в один, читается из другого."""
    left, right = MemoryChannel('left', quantum), MemoryChannel('right', quantum)
    left._bind(right)
    right._bind(left)
    return left, right


def text_only(*texts, author=None, identifier=None, time=None):
    """Сообщение из текстовых чанков."""
    return Message(tuple(TextChunk(text) for text in texts), author=author, identifier=identifier, time=time)


class _TransportMixin:
    def make_transport_kernel(self, **overrides):
        return self.make_kernel_for_structures(**overrides)

    @staticmethod
    def text_protocol(kernel=None, **kwargs):
        context = KernelUnpackContext(kernel) if kernel is not None else DetachedUnpackContext()
        return TextTransportProtocol(unpack_context=context, **kwargs)

    @staticmethod
    def native_protocol(kernel=None, *, detached=False, **mode_overrides):
        """Нативный протокол: с ядром — адресат с ядром; `detached=True` — сторона без ядра на приёме."""
        if detached:
            pack = modes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL, **mode_overrides)
            return NativeTransportProtocol(pack_modes=pack, unpack_context=DetachedUnpackContext(), kernel=kernel)
        pack = modes(recipient=RECIPIENT_PROCESS_WITH_KERNEL, **mode_overrides)
        return NativeTransportProtocol(pack_modes=pack, unpack_context=KernelUnpackContext(kernel), kernel=kernel)

    def transceiver(self, channel, protocol, *, kernel=None, alive=None, name='t'):
        link = Transceiver(channel, protocol, alive=alive if alive is not None else (lambda: True), kernel=kernel,
                           quantum=QUANTUM, name=name)
        self.addAsyncCleanup(link.close_async) if hasattr(self, 'addAsyncCleanup') else None
        return link

    @staticmethod
    def feed_all(decoder, data, step=None):
        """Скормить декодеру данные нарезкой `step` байт (`None` — целиком) и собрать единицы; затем `finish()`."""
        units = []
        if step is None:
            units.extend(decoder.feed(data))
        else:
            for start in range(0, len(data), step):
                units.extend(decoder.feed(data[start:start + step]))
        units.extend(decoder.finish())
        return units


class TransportContractCase(_TransportMixin, StructuralContractCase):
    pass


class TransportAsyncContractCase(_TransportMixin, StructuralAsyncContractCase):
    pass
