# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Домен `stdio.*` — байтовые потоки процессов, свои и дочерних (041_builtin «stdio»; ТЗ 1.11б §2.6).

Единый дом потоков: талоны потоков даёт `proc.spawn` (пайпы ребёнка) или `stdio.self` (собственные дескрипторы
0, 1, 2). Чтение — итераторная тройка `stdio.read.begin/next/finish`: `next` ждёт данных не дольше `timeout`
секунд (POSIX — `select`, Windows — `PeekNamedPipe` через `ctypes` с опросом малым шагом) и возвращает непустые
байты, пустые байты (данных нет) или `None` (конец потока) — исключений по таймауту нет. Запись — целиком, без
буферизации Python (сброс не нужен: потоки открыты без буфера). `stdio.close` закрывает поток и гасит талон:
для stdin ребёнка собеседник получает конец потока. Тела — функции без замыканий; единственное место ядра,
где `select`/`os.read`/дескрипторы легальны. Категория `local`. Протокол, границы единиц, сообщения — не здесь.
"""
import functools
import io
import sys
import time

from kernel.acts import names as act_names
from kernel.acts.builtin._shared import check_bytes, deadline_sanity
from kernel.acts.model import ASYNC, KIND_BARE, PRIVATE, PUBLIC, SYNC, ActArgument
from kernel.acts.results import StdioHandles
from sync.threads import run_blocking

CATEGORIES = ('local',)
#: Запас дедлайна блокирующего шага сверх таймаута вызывающего.
STEP_DEADLINE = 60.0
#: Шаг опроса пайпа на Windows, где `select` на пайпах не работает.
PEEK_STEP = 0.005

if sys.platform == 'win32':
    import ctypes
    import ctypes.wintypes
    import msvcrt

    def _wait_readable(fd, timeout):
        """Есть ли данные в пайпе (или он закрыт) в течение `timeout` секунд — `PeekNamedPipe`."""
        handle = msvcrt.get_osfhandle(fd)
        available = ctypes.wintypes.DWORD(0)
        deadline = time.monotonic() + timeout
        while True:
            ok = ctypes.windll.kernel32.PeekNamedPipe(ctypes.wintypes.HANDLE(handle), None, 0, None,
                                                      ctypes.byref(available), None)
            if not ok or available.value:
                return True                       # данные есть, либо пайп сломан — чтение отдаст конец потока
            if time.monotonic() >= deadline:
                return False
            time.sleep(PEEK_STEP)
else:
    import select

    def _wait_readable(fd, timeout):
        ready, _, _ = select.select([fd], [], [], timeout)
        return bool(ready)


def _check_timeout(timeout, what):
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout < 0:
        raise ValueError(f'{what}: timeout — секунды ≥ 0, получено {timeout!r}')
    return float(timeout)


def _check_fd(fd, what):
    if not isinstance(fd, int) or isinstance(fd, bool) or fd < 0:
        raise ValueError(f'stdio.self: {what} — номер дескриптора ≥ 0, получено {fd!r}')
    return fd


def self_handles(stdin_fd=0, stdout_fd=1, stderr_fd=2, *, quarantine):
    """Талоны собственных потоков процесса по явным дескрипторам. Канал процесса вверх идёт по сохранённой копии
    stdout (точка входа перенаправляет 1 в stderr первым действием, 070 §2 п.1), поэтому дескрипторы — аргументами,
    а не «0, 1, 2 как есть». Приватный акт: собственный канал процесса держит ядро (ТЗ 1.14 §1 п.4)."""
    return StdioHandles(quarantine.issue_talon(io.FileIO(_check_fd(stdin_fd, 'stdin_fd'), 'rb', closefd=False)),
                        quarantine.issue_talon(io.FileIO(_check_fd(stdout_fd, 'stdout_fd'), 'wb', closefd=False)),
                        quarantine.issue_talon(io.FileIO(_check_fd(stderr_fd, 'stderr_fd'), 'wb', closefd=False)))


def _begin(stream_talon, chunk_size, quarantine, what):
    if not isinstance(chunk_size, int) or isinstance(chunk_size, bool) or chunk_size < 1:
        raise ValueError(f'{what}: chunk_size — целое ≥ 1, получено {chunk_size!r}')
    stream = quarantine.by_talon(stream_talon)
    return quarantine.issue_talon((stream, chunk_size))


async def read_begin(stream_talon, chunk_size, *, quarantine):
    return _begin(stream_talon, chunk_size, quarantine, 'stdio.read.begin')


def read_begin_sync(stream_talon, chunk_size, *, quarantine):
    return _begin(stream_talon, chunk_size, quarantine, 'stdio.read.begin_sync')


def _read_step(stream, size, timeout):
    """Порция: непустые байты; `b''` — данных нет за таймаут; `None` — конец потока (пустое чтение, сломанный
    пайп) или поток закрыт своим `stdio.close`. Любая другая ошибка дескриптора — наверх: дескриптор, закрытый
    чужими руками, — не конец потока (ТЗ 1.15ж, пакет 1.4)."""
    if stream.closed:
        return None
    try:
        if not _wait_readable(stream.fileno(), timeout):
            return b''
        data = stream.read(size)
    except BrokenPipeError:
        return None
    except (OSError, ValueError):
        if stream.closed:
            return None                           # своё закрытие посреди шага
        raise
    return data if data else None


async def read_next(reader_talon, timeout, *, quarantine):
    """Следующая порция: байты, `b''` (ничего за таймаут) или `None` (конец потока)."""
    timeout = _check_timeout(timeout, 'stdio.read.next')
    stream, size = quarantine.by_talon(reader_talon)
    return await run_blocking(_read_step, stream, size, timeout, sanity=deadline_sanity(timeout + STEP_DEADLINE))


def read_next_sync(reader_talon, timeout, *, quarantine):
    """Синхронный двойник `next` для потока читателя канала: блокирует свой поток не дольше `timeout` секунд."""
    timeout = _check_timeout(timeout, 'stdio.read.next_sync')
    stream, size = quarantine.by_talon(reader_talon)
    return _read_step(stream, size, timeout)


async def read_finish(reader_talon, *, quarantine):
    """Погасить талон чтения; свой, погашенный раньше, — тихий успех (ТЗ 1.15ж, пакет 2.6; вердикт 3.7)."""
    quarantine.try_revoke_talon(reader_talon)
    return None


def read_finish_sync(reader_talon, *, quarantine):
    quarantine.try_revoke_talon(reader_talon)
    return None


def _write_all(stream, data):
    view = memoryview(data)
    written = 0
    while written < len(view):
        count = stream.write(view[written:])
        if count is None:
            raise OSError('stdio.write: поток не принял байты (неблокирующий дескриптор?)')
        written += count
    return written


async def write(stream_talon, data, *, quarantine):
    """Записать байты целиком; потоки без буфера, сброс не нужен."""
    stream = quarantine.by_talon(stream_talon)
    try:
        return await run_blocking(_write_all, stream, check_bytes(data), sanity=deadline_sanity(STEP_DEADLINE))
    except BrokenPipeError:
        raise BrokenPipeError('stdio.write: собеседник закрыл поток') from None


def write_sync(stream_talon, data, *, quarantine):
    """Синхронный двойник записи для потока писателя канала: байты целиком."""
    stream = quarantine.by_talon(stream_talon)
    try:
        return _write_all(stream, check_bytes(data))
    except BrokenPipeError:
        raise BrokenPipeError('stdio.write_sync: собеседник закрыл поток') from None


def close(stream_talon, *, quarantine):
    """Закрыть поток и погасить талон (stdin ребёнка — конец потока собеседнику). Повторное закрытие своего талона
    — тихий успех (ТЗ 1.15ж, пакет 2.6; вердикт 3.7); чужой или неизвестный талон — `TalonError`."""
    revoked, stream = quarantine.try_revoke_talon(stream_talon)
    if not revoked:
        return None
    try:
        stream.close()
    except OSError:
        pass
    return None


# --- асинхронные двойники синхронных актов ---

async def self_handles_async(stdin_fd=0, stdout_fd=1, stderr_fd=2, *, quarantine):
    return await run_blocking(functools.partial(self_handles, stdin_fd, stdout_fd, stderr_fd, quarantine=quarantine),
                              sanity=deadline_sanity(STEP_DEADLINE))


async def close_async(stream_talon, *, quarantine):
    return await run_blocking(functools.partial(close, stream_talon, quarantine=quarantine), sanity=deadline_sanity(STEP_DEADLINE))


def _acts(kernel=None):
    from kernel.acts.builtin.providers import ActSpec
    T = ActArgument('talon', kind='talon')

    FDS = tuple(ActArgument(name, kind='int') for name in ('stdin_fd', 'stdout_fd', 'stderr_fd'))

    def spec(name, body, description, arguments=(), sync=SYNC, visibility=PUBLIC):
        return ActSpec(name, body, CATEGORIES, arguments, sync, description, KIND_BARE, visibility)
    specs = (
        spec(act_names.STDIO_SELF_ACT_NAME, self_handles, 'талоны собственных stdin/stdout/stderr по дескрипторам',
             FDS, visibility=PRIVATE),
        spec(act_names.STDIO_READ_BEGIN_ACT_NAME, read_begin, 'начать чтение потока порциями → талон читателя',
             (T, ActArgument('chunk_size', kind='int')), ASYNC),
        spec(act_names.STDIO_READ_NEXT_ACT_NAME, read_next, 'порция: байты, b\'\' (нет данных) или None (конец)',
             (T, ActArgument('timeout', kind='number')), ASYNC),
        spec(act_names.STDIO_READ_FINISH_ACT_NAME, read_finish, 'завершить чтение', (T,), ASYNC),
        spec(act_names.STDIO_WRITE_ACT_NAME, write, 'записать байты целиком', (T, ActArgument('data', kind='bytes')), ASYNC),
        spec(act_names.STDIO_CLOSE_ACT_NAME, close, 'закрыть поток и погасить талон', (T,)),
        spec(act_names.STDIO_READ_BEGIN_SYNC_ACT_NAME, read_begin_sync, 'начать чтение порциями (синхронно)',
             (T, ActArgument('chunk_size', kind='int'))),
        spec(act_names.STDIO_READ_NEXT_SYNC_ACT_NAME, read_next_sync, 'порция синхронно: байты, b\'\' или None',
             (T, ActArgument('timeout', kind='number'))),
        spec(act_names.STDIO_READ_FINISH_SYNC_ACT_NAME, read_finish_sync, 'завершить чтение (синхронно)', (T,)),
        spec(act_names.STDIO_WRITE_SYNC_ACT_NAME, write_sync, 'записать байты целиком (синхронно)',
             (T, ActArgument('data', kind='bytes'))),
    )
    # Асинхронные двойники — у синхронных актов с телом-двойником в модуле (у синхронных двойников потоков их нет:
    # асинхронная форма уже есть — сам исходный акт).
    twins = tuple(ActSpec(act_names.async_twin(s.name), globals()[f'{s.body.__name__}_async'], s.categories, s.arguments, ASYNC,
                          f'{s.description} (асинхронно)', s.kind, s.visibility)
                  for s in specs if s.sync == SYNC and f'{s.body.__name__}_async' in globals())
    return specs + twins


ACTS = _acts
