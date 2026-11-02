# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Дверь хоста microvideo стороны воркера пула (арх §9.2; контракт — `lib/microvideo/host.py`).

Код внешней среды: процесс системы его не импортирует, работает он только в воркере пула менеджера мультимодальности
(и в дочерних процессах многопроцессного декода), где ядра нет. Дверь — наследник двери по умолчанию либы:

- `file_open` — чтение окнами из чанка: путь — `ChunkPath` (обёртка над чанком стороны без ядра), ролик в память не
  поднимается; любой другой путь — отказ: файлов вне ленты у эффектора нет;
- `audio_library` — копия microaudio модуля; `native_core` — ядро Rust или `None` по `[native].enabled`;
- `cpu_count` — предел процессов декода из `[decode].max_processes` (вычислен в `init`, приходит параметром);
- процессы, общая память, условия и каналы — двери по умолчанию либы; дочерний процесс ставит себе эту же дверь и
  умирает вместе с воркером: пул убивает группу процессов воркера целиком (045 §8), а на Linux ребёнок ещё и просит
  у ядра ОС сигнал при смерти родителя;
- асинхронной сессии либы (`stdio_process_start`) модуль не пользуется (арх §9.2) — отказ.

⚠ Аргументы дочерним процессам и данные по каналам дверь по умолчанию передаёт pickle — так устроен контракт
microvideo 1.2.0. Канон (арх §9.2) требует 078 и функцию задачи по имени; решение владельца 02.11 — работать на том,
что есть, и убрать pickle в самой либе (TODO модуля)."""
import concurrent.futures
import concurrent.futures.process
import contextlib
import ctypes
import os
import sys
import tempfile
import time

from modules.video_audio.lib import microaudio, microvideo
from modules.video_audio.lib.microvideo.host_default import DefaultHost

#: Сигнал при смерти родителя (Linux, `prctl(PR_SET_PDEATHSIG, SIGKILL)`).
_PR_SET_PDEATHSIG = 1
_SIGKILL = 9


class ChunkPath:
    """«Путь» для `microvideo.open`: чанк стороны без ядра. `__fspath__` — видимое имя (для текстов ошибок либы)."""

    __slots__ = ('chunk',)

    def __init__(self, chunk):
        self.chunk = chunk

    def __fspath__(self):
        return self.chunk.visible_name


class _ChunkFile:
    """Файл двери над чанком: `size`, `read(offset, n)` синхронной попыткой (в воркере удаётся всегда)."""

    __slots__ = ('_chunk', 'size')

    def __init__(self, chunk):
        self._chunk = chunk
        self.size = chunk.size

    def read(self, offset, n):
        n = max(0, min(n, self.size - offset))
        if n == 0:
            return b''
        data = self._chunk.try_read(offset, n)
        if data is None:
            raise OSError(f'body of {self._chunk.visible_name} is not readable in the worker')
        return bytes(data)

    def close(self):
        self._chunk = None


def _die_with_parent():
    if sys.platform.startswith('linux'):
        ctypes.CDLL(None, use_errno=True).prctl(_PR_SET_PDEATHSIG, _SIGKILL, 0, 0, 0)


def _child_install(config):
    _die_with_parent()
    microvideo.set_host(WorkerVideoHost(**config))


def _child_run(config, target, args):
    _child_install(config)
    target(*args)


#: Многопроцессный декод на машине — один (решение владельца 02.11): замок на файле ОС, общий для всех процессов
#: машины; ждут его без бесконечного ожидания — попытка, сон `DECODE_LOCK_PAUSE` секунд, проверка, что родитель
#: (процесс системы, держащий пул) ещё жив, снова попытка. Умер процесс — ОС отпускает замок сама.
DECODE_LOCK_NAME = 'fmaos-video-audio-decode.lock'
DECODE_LOCK_PAUSE = 1.0


def _try_lock(handle):
    if sys.platform == 'win32':
        import msvcrt
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    import fcntl
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def _unlock(handle):
    if sys.platform == 'win32':
        import msvcrt
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def decode_lock():
    """Один многопроцессный декод на машину: остальные ждут очереди квантами по секунде."""
    parent = os.getppid()
    with open(os.path.join(tempfile.gettempdir(), DECODE_LOCK_NAME), 'a+b') as handle:
        while not _try_lock(handle):
            if os.getppid() != parent:
                raise OSError('the system process is gone: the decode is not needed any more')
            time.sleep(DECODE_LOCK_PAUSE)
        try:
            yield
        finally:
            _unlock(handle)


class WorkerVideoHost(DefaultHost):
    """Дверь microvideo в воркере пула и в его детях."""

    def __init__(self, native=True, processes=1):
        super().__init__(native=native, audio=True)
        self._worker = {'native': bool(native), 'processes': max(1, int(processes))}

    def file_open(self, path):
        if not isinstance(path, ChunkPath):
            raise OSError('video is read only from feed attachments in the worker')
        return _ChunkFile(path.chunk)

    def audio_library(self):
        return microaudio

    def cpu_count(self):
        return self._worker['processes']

    def process_start(self, target, args):
        process = self._ctx.Process(target=_child_run, args=(self._worker, target, tuple(args)), daemon=True)
        process.start()
        return _Handle(process)

    def parallel_map(self, target, tasks, workers):
        tasks = list(tasks)
        try:
            with decode_lock(), concurrent.futures.ProcessPoolExecutor(
                    max_workers=max(1, min(int(workers), self._worker['processes'])), mp_context=self._spawn,
                    initializer=_child_install, initargs=(self._worker,)) as executor:
                return list(executor.map(target, tasks))
        except concurrent.futures.process.BrokenProcessPool as error:
            raise OSError(f'decode process ended abruptly: {error}') from error

    async def stdio_process_start(self, target, args):
        raise OSError('the asynchronous session of microvideo is not used by the module')


class _Handle:
    __slots__ = ('_process',)

    def __init__(self, process):
        self._process = process

    def is_alive(self):
        return self._process.is_alive()

    def join(self, timeout):
        self._process.join(timeout)

    def terminate(self):
        self._process.terminate()


#: Дверь одна на процесс (контракт либы); ядро Rust грузится один раз — двери кешируются по настройке.
_DOORS = {}


def install(native, processes):
    """Поставить дверь воркера (одну на сочетание настроек) и вернуть её."""
    key = (bool(native), max(1, int(processes)))
    door = _DOORS.get(key)
    if door is None:
        door = _DOORS.setdefault(key, WorkerVideoHost(*key))
    microvideo.set_host(door)
    return door
