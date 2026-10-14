# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конечная точка канала мира (записка `design_process_rooms.md` §1): байты ↔ внешний мир синхронно, для собственных
потоков канала. Боевые: `ActEndpoint` над талонами потоков и синхронными актами `stdio.*_sync` (пайпы дочерних
процессов) и `EnvironmentEndpoint` над приватными актами `environment.*` (канал вверх — байты среды, данные хозяином;
записка `design_bootstrap_and_run.md` §2.2). Что ходит по байтам, они не знают."""
from kernel.acts import TalonError
from kernel.acts import names as act_names
from sync.atomic import Atomic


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

    def release_reader(self):
        """Поток чтения уходит: отпустить ресурсы стороны чтения (ТЗ 1.15ж, пакет 2.10). По умолчанию — нечего."""

    def release_writer(self):
        """Поток записи уходит: отпустить ресурсы стороны записи. По умолчанию — нечего."""


class ActEndpoint(ChannelEndpoint):
    """Конечная точка над талонами потоков (`stdio.self` или пайпы `ChildProcess`): чтение — `stdio.read.*_sync`,
    запись — `stdio.write_sync`. Талоны выданы идентичности создателя — потоки канала наследуют её контекстом.
    `owns_talons=False` — талоны гасит их владелец (`ChildProcess.close_async`), точка только завершает чтение.

    Гасит талоны тот, кто ими пользуется (ТЗ 1.15ж, пакет 2.10: CH-11): `close()` только ставит флаг; поток чтения на
    выходе зовёт `release_reader`, поток записи — `release_writer`. Закрытие из цикла больше не гасит поток посреди
    многошаговой записи, и талон чтения, взятый после закрытия, не остаётся в карантине навсегда."""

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
                if self._closed:                     # закрыли между проверкой и началом чтения: талон — не держать
                    self.release_reader()
                    return None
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
        """Флаг «закрыта»: потоки увидят его на ближайшем шаге и отпустят свои талоны сами."""
        self._closed = True

    def release_reader(self):
        reader, self._reader = self._reader, None
        if reader is not None:
            self._finish.run(reader)                 # повтор своего — тихий успех акта; чужой — громко (X-12)
        if self._owns:
            self._safe_close(self._read_talon)

    def release_writer(self):
        if self._owns:
            self.close_write()

    def _safe_close(self, talon):
        if talon is None:
            return
        self._close_act.run(talon)                   # погашен владельцем процесса раньше — тихий успех акта (X-12)


class EnvironmentEndpoint(ChannelEndpoint):
    """Конечная точка канала вверх над байтами внешней среды: чтение — `environment.read`, запись —
    `environment.write`, закрытие записи — `environment.close_write`. Пару функций хозяина ядро кладёт в свой
    карантин до постройки канала; точка зовёт только акты."""

    def __init__(self, kernel, *, chunk_size, name):
        get = kernel.acts.kernel_get_act_atomic
        self._read = get(act_names.ENVIRONMENT_READ_ACT_NAME)
        self._write = get(act_names.ENVIRONMENT_WRITE_ACT_NAME)
        self._close_write = get(act_names.ENVIRONMENT_CLOSE_WRITE_ACT_NAME)
        self._chunk = chunk_size
        self._write_closed = Atomic(0)
        self._closed = Atomic(0)
        self.name = name

    def read_step(self, timeout):
        if self._closed.get():
            return None
        return self._read.run(self._chunk, timeout).value

    def write_all(self, data):
        if self._write_closed.get():
            raise BrokenPipeError(f'канал {self.name}: сторона записи закрыта')
        self._write.run(data)

    def close_write(self):
        if self._write_closed.compare_exchange(0, 1) == 0:
            self._close_write.run()

    def close(self):
        self.close_write()
        self._closed.set(1)
