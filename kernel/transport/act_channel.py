# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Канал байт поверх актов `stdio.*` по талонам карантина (ТЗ 1.11б §2.4): чтение — тройка `stdio.read.*`,
запись — `stdio.write`, закрытие — `stdio.close`. Чьи талоны (ребёнка, собственных потоков) — канал не знает.
Отдельный модуль, потому что ему нужно ядро; остальной транспорт пригоден стороне без ядра."""
from kernel.acts import names as act_names
from kernel.transport.channel import TransportChannel
from kernel.transport.errors import CLOSE_CLOSED, TransportChannelError, TransportClosedError


class ActStdioChannel(TransportChannel):
    """Канал поверх актов `stdio.*`: чтение — тройка `stdio.read.*` по талону потока, запись — `stdio.write`,
    закрытие — `stdio.close`. Любая из сторон может отсутствовать."""

    def __init__(self, kernel, *, read_talon=None, write_talon=None, chunk_size=None, quantum=None, name='stdio'):
        if kernel is None:
            raise TypeError('ActStdioChannel: нужно ядро — акты зовутся через него')
        if read_talon is None and write_talon is None:
            raise TransportChannelError(f'канал {name}: ни талона чтения, ни талона записи')
        self._kernel = kernel
        self._name = name
        self._read_talon = read_talon
        self._write_talon = write_talon
        self._reader_talon = None
        settings = kernel.settings
        self._chunk_size = chunk_size if chunk_size is not None else settings.transport_read_chunk_bytes
        self._quantum = quantum if quantum is not None else settings.transport_wait_quantum
        get = kernel.acts.kernel_get_act_atomic
        self._read_begin = get(act_names.STDIO_READ_BEGIN_ACT_NAME)
        self._read_next = get(act_names.STDIO_READ_NEXT_ACT_NAME)
        self._read_finish = get(act_names.STDIO_READ_FINISH_ACT_NAME)
        self._write = get(act_names.STDIO_WRITE_ACT_NAME)
        self._close = get(act_names.STDIO_CLOSE_ACT_NAME)
        self._open = True
        self._write_closed = write_talon is None
        self._read_closed = read_talon is None

    @property
    def name(self):
        return self._name

    @property
    def is_open(self):
        return self._open

    async def push_bytes_async(self, data):
        if self._write_closed or not self._open:
            raise TransportClosedError(CLOSE_CLOSED, f'канал {self._name}: сторона записи закрыта')
        await self._write.run_async(self._write_talon, data if isinstance(data, bytes) else bytes(data))

    async def pop_bytes_async(self):
        if self._read_closed or not self._open:
            return None
        if self._reader_talon is None:
            self._reader_talon = (await self._read_begin.run_async(self._read_talon, self._chunk_size)).value
        piece = (await self._read_next.run_async(self._reader_talon, self._quantum)).value
        if piece is None:
            await self._finish_reader()
            self._read_closed = True
        return piece

    async def _finish_reader(self):
        talon, self._reader_talon = self._reader_talon, None
        if talon is not None:
            await self._read_finish.run_async(talon)

    async def close_write_async(self):
        if not self._write_closed:
            self._write_closed = True
            self._close.run(self._write_talon)

    async def close_async(self):
        if not self._open:
            return
        self._open = False
        await self.close_write_async()
        await self._finish_reader()
        if not self._read_closed or self._read_talon is not None:
            self._read_closed = True
            if self._read_talon is not None:
                self._close.run(self._read_talon)
                self._read_talon = None


