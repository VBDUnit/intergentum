# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каналы байт транспорта (ТЗ 1.11б §2.4): байты туда и обратно, границ единиц канал не знает.

Канал поверх актов — `ActStdioChannel` в `act_channel.py` (ему нужно ядро). Здесь — контракт и `DescriptorChannel` — сырые дескрипторы напрямую, ТОЛЬКО для процесса без ядра (воркер пула):
сторож в конструкторе и в каждом методе отказывает, если в процессе стартовал менеджер внешнего взаимодействия
(модуль `kernel.system_acts` импортирован и акты привязаны) — внешний мир тогда только через акты. Проверка —
через `sys.modules`, без импорта ядра: этот модуль ядра не импортирует и обязан работать там, где ядра нет.
Здесь единственное место транспорта, где `os.read`/`os.write`/`select` легальны (ТЗ §3 п.1).
"""
import os
import sys
import time

from kernel.transport.errors import ActsRequiredError, TransportChannelError, TransportClosedError, CLOSE_CLOSED
from sync.errors import WaitExhaustedError
from sync.threads import run_blocking

#: Порция чтения по умолчанию у стороны без ядра (у стороны с ядром — настройка `transport_read_chunk_bytes`).
DEFAULT_CHUNK_SIZE = 1 << 20
#: Квант ожидания по умолчанию у стороны без ядра.
DEFAULT_QUANTUM = 0.05
#: Шаг опроса пайпа на Windows.
PEEK_STEP = 0.005


class TransportChannel:
    """Контракт канала байт."""

    @property
    def is_open(self):
        raise NotImplementedError

    async def push_bytes_async(self, data):
        """Записать байты целиком (с доставкой собеседнику — буферов на нашей стороне не остаётся)."""
        raise NotImplementedError

    async def pop_bytes_async(self):
        """Следующая порция: непустые байты; `b''` — ничего за квант; `None` — конец потока."""
        raise NotImplementedError

    async def close_write_async(self):
        """Закрыть сторону записи: собеседник увидит конец потока."""
        raise NotImplementedError

    async def close_async(self):
        """Закрыть обе стороны; идемпотентно."""
        raise NotImplementedError


if sys.platform == 'win32':
    import ctypes
    import ctypes.wintypes
    import msvcrt

    def _wait_readable(fd, timeout):
        handle = msvcrt.get_osfhandle(fd)
        available = ctypes.wintypes.DWORD(0)
        deadline = time.monotonic() + timeout
        while True:
            ok = ctypes.windll.kernel32.PeekNamedPipe(ctypes.wintypes.HANDLE(handle), None, 0, None,
                                                      ctypes.byref(available), None)
            if not ok or available.value:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(PEEK_STEP)
else:
    import select

    def _wait_readable(fd, timeout):
        ready, _, _ = select.select([fd], [], [], timeout)
        return bool(ready)


def _refuse_if_acts_manager_present():
    module = sys.modules.get('kernel.system_acts')
    if module is not None and module.is_bound():
        raise ActsRequiredError('в процессе есть менеджер внешнего взаимодействия — внешний мир только через акты '
                                '(DescriptorChannel — для процесса без ядра)')


def _read_step(fd, size, timeout):
    """Порция: непустые байты; `b''` — данных нет за таймаут; `None` — конец потока (пустое чтение или сломанный
    пайп). Любая другая ошибка дескриптора — наверх: закрытый чужими руками дескриптор — не конец потока
    (ТЗ 1.15ж, пакет 1.4)."""
    if not _wait_readable(fd, timeout):
        return b''
    try:
        data = os.read(fd, size)
    except BrokenPipeError:
        return None
    return data if data else None


def _write_all(fd, data):
    view = memoryview(data)
    written = 0
    while written < len(view):
        written += os.write(fd, view[written:])
    return written


class DescriptorChannel(TransportChannel):
    """Канал на сырых дескрипторах — только там, где ядра нет (сторож `ActsRequiredError`)."""

    def __init__(self, *, read_fd=None, write_fd=None, chunk_size=DEFAULT_CHUNK_SIZE, quantum=DEFAULT_QUANTUM):
        _refuse_if_acts_manager_present()
        if read_fd is None and write_fd is None:
            raise TransportChannelError('DescriptorChannel: ни дескриптора чтения, ни дескриптора записи')
        self._read_fd = read_fd
        self._write_fd = write_fd
        self._chunk_size = chunk_size
        self._quantum = quantum
        self._open = True
        self._write_closed = write_fd is None
        self._read_closed = read_fd is None

    @property
    def is_open(self):
        _refuse_if_acts_manager_present()
        return self._open

    def _still_open(self):
        """`sanity` блокирующих шагов: ждать осмысленно, пока канал не закрыт владельцем."""
        return self._open

    async def push_bytes_async(self, data):
        _refuse_if_acts_manager_present()
        if self._write_closed or not self._open:
            raise TransportClosedError(CLOSE_CLOSED, 'DescriptorChannel: сторона записи закрыта')
        await run_blocking(_write_all, self._write_fd, data, sanity=self._still_open)

    async def pop_bytes_async(self):
        _refuse_if_acts_manager_present()
        if self._read_closed or not self._open:
            return None
        try:
            piece = await run_blocking(_read_step, self._read_fd, self._chunk_size, self._quantum,
                                       sanity=self._still_open)
        except (WaitExhaustedError, OSError):
            if not self._open:
                return None                      # своё закрытие посреди шага — конец потока, не ошибка
            raise
        if piece is None:
            self._read_closed = True
        return piece

    async def close_write_async(self):
        _refuse_if_acts_manager_present()
        if not self._write_closed:
            self._write_closed = True
            os.close(self._write_fd)

    async def close_async(self):
        _refuse_if_acts_manager_present()
        if not self._open:
            return
        self._open = False
        await self.close_write_async()
        if not self._read_closed:
            self._read_closed = True
            os.close(self._read_fd)
