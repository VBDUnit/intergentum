# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конечная точка канала мира (записка `design_process_rooms.md` §1): байты ↔ внешний мир синхронно, для собственных
потоков канала. Боевая — `ActEndpoint` над талонами потоков и синхронными актами `stdio.*_sync`; что ходит по
байтам, она не знает."""
from kernel.acts import TalonError
from kernel.acts import names as act_names


class ChannelEndpoint:
    """Контракт конечной точки: синхронно, из одного потока чтения и одного потока записи."""

    def read_step(self, timeout):
        """Порция: непустые байты; `b''` — данных нет за `timeout` секунд; `None` — конец потока."""
        raise NotImplementedError

    def write_all(self, data):
        """Записать байты целиком; собеседник закрыл поток — `BrokenPipeError`."""
        raise NotImplementedError

    def close_write(self):
        """Закрыть сторону записи: собеседнику — конец потока. Идемпотентно."""
        self.close()

    def close(self):
        """Закрыть обе стороны. Идемпотентно."""
        raise NotImplementedError


class ActEndpoint(ChannelEndpoint):
    """Конечная точка над талонами потоков (`stdio.self` или пайпы `ChildProcess`): чтение — `stdio.read.*_sync`,
    запись — `stdio.write_sync`. Талоны выданы идентичности создателя — потоки канала наследуют её контекстом.
    `owns_talons=False` — талоны гасит их владелец (`ChildProcess.close_async`), точка только завершает чтение."""

    def __init__(self, kernel, *, read_talon=None, write_talon=None, chunk_size, owns_talons=True, name):
        get = kernel.acts.kernel_get_act_atomic
        self._begin = get(act_names.STDIO_READ_BEGIN_SYNC_ACT_NAME)
        self._next = get(act_names.STDIO_READ_NEXT_SYNC_ACT_NAME)
        self._finish = get(act_names.STDIO_READ_FINISH_SYNC_ACT_NAME)
        self._write = get(act_names.STDIO_WRITE_SYNC_ACT_NAME)
        self._close_act = get(act_names.STDIO_CLOSE_ACT_NAME)
        self._read_talon = read_talon
        self._write_talon = write_talon
        self._chunk = chunk_size
        self._owns = owns_talons
        self._reader = None
        self._write_closed = write_talon is None
        self._closed = False
        self.name = name

    def read_step(self, timeout):
        if self._read_talon is None or self._closed:
            return None
        try:
            if self._reader is None:
                self._reader = self._begin.run(self._read_talon, self._chunk).value
            return self._next.run(self._reader, timeout).value
        except TalonError:
            return None                              # поток погашен владельцем — для читателя это конец

    def write_all(self, data):
        if self._write_closed:
            raise BrokenPipeError(f'канал «{self.name}»: сторона записи закрыта')
        try:
            self._write.run(self._write_talon, data)
        except TalonError:
            raise BrokenPipeError(f'канал «{self.name}»: талон записи погашен') from None

    def close_write(self):
        if self._write_closed:
            return
        self._write_closed = True
        # Конец потока собеседнику — закрытием его стороны чтения; у пайпа ребёнка повторное закрытие владельцем
        # процесса безвредно (талон уже погашен — `ChildProcess` это переносит).
        self._safe_close(self._write_talon)

    def close(self):
        if self._closed:
            return
        self._closed = True
        reader, self._reader = self._reader, None
        if reader is not None:
            try:
                self._finish.run(reader)
            except TalonError:
                pass
        if self._owns:
            self.close_write()
            self._safe_close(self._read_talon)

    def _safe_close(self, talon):
        if talon is None:
            return
        try:
            self._close_act.run(talon)
        except TalonError:
            pass                                     # уже погашен владельцем процесса — закрывать нечего
