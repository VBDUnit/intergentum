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
from kernel.acts.model import ASYNC, KIND_BARE, PUBLIC, SYNC, ActArgument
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


def self_handles(*, quarantine):
    """Талоны собственных потоков процесса — дескрипторы 0, 1, 2 такими, какие они в момент вызова."""
    return StdioHandles(quarantine.issue_talon(io.FileIO(0, 'rb', closefd=False)),
                        quarantine.issue_talon(io.FileIO(1, 'wb', closefd=False)),
                        quarantine.issue_talon(io.FileIO(2, 'wb', closefd=False)))


async def read_begin(stream_talon, chunk_size, *, quarantine):
    if not isinstance(chunk_size, int) or isinstance(chunk_size, bool) or chunk_size < 1:
        raise ValueError(f'stdio.read.begin: chunk_size — целое ≥ 1, получено {chunk_size!r}')
    stream = quarantine.by_talon(stream_talon)
    return quarantine.issue_talon((stream, chunk_size))


def _read_step(stream, size, timeout):
    """Порция: непустые байты; `b''` — данных нет за таймаут; `None` — конец потока или поток закрыт."""
    if stream.closed:
        return None
    try:
        if not _wait_readable(stream.fileno(), timeout):
            return b''
        data = stream.read(size)
    except (OSError, ValueError):
        return None
    return data if data else None


async def read_next(reader_talon, timeout, *, quarantine):
    """Следующая порция: байты, `b''` (ничего за таймаут) или `None` (конец потока)."""
    timeout = _check_timeout(timeout, 'stdio.read.next')
    stream, size = quarantine.by_talon(reader_talon)
    return await run_blocking(_read_step, stream, size, timeout, sanity=deadline_sanity(timeout + STEP_DEADLINE))


async def read_finish(reader_talon, *, quarantine):
    quarantine.revoke_talon(reader_talon)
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


def close(stream_talon, *, quarantine):
    """Закрыть поток и погасить талон (stdin ребёнка — конец потока собеседнику)."""
    stream = quarantine.revoke_talon(stream_talon)
    try:
        stream.close()
    except OSError:
        pass
    return None


# --- асинхронные двойники синхронных актов ---

async def self_handles_async(*, quarantine):
    return await run_blocking(functools.partial(self_handles, quarantine=quarantine), sanity=deadline_sanity(STEP_DEADLINE))


async def close_async(stream_talon, *, quarantine):
    return await run_blocking(functools.partial(close, stream_talon, quarantine=quarantine), sanity=deadline_sanity(STEP_DEADLINE))


def _acts(kernel=None):
    from kernel.acts.builtin.providers import ActSpec
    T = ActArgument('talon', kind='talon')

    def spec(name, body, description, arguments=(), sync=SYNC):
        return ActSpec(name, body, CATEGORIES, arguments, sync, description, KIND_BARE, PUBLIC)
    specs = (
        spec(act_names.STDIO_SELF_ACT_NAME, self_handles, 'талоны собственных stdin/stdout/stderr'),
        spec(act_names.STDIO_READ_BEGIN_ACT_NAME, read_begin, 'начать чтение потока порциями → талон читателя',
             (T, ActArgument('chunk_size', kind='int')), ASYNC),
        spec(act_names.STDIO_READ_NEXT_ACT_NAME, read_next, 'порция: байты, b\'\' (нет данных) или None (конец)',
             (T, ActArgument('timeout', kind='number')), ASYNC),
        spec(act_names.STDIO_READ_FINISH_ACT_NAME, read_finish, 'завершить чтение', (T,), ASYNC),
        spec(act_names.STDIO_WRITE_ACT_NAME, write, 'записать байты целиком', (T, ActArgument('data', kind='bytes')), ASYNC),
        spec(act_names.STDIO_CLOSE_ACT_NAME, close, 'закрыть поток и погасить талон', (T,)),
    )
    twins = tuple(ActSpec(f'{s.name}_async', globals()[f'{s.body.__name__}_async'], s.categories, s.arguments, ASYNC,
                          f'{s.description} (асинхронно)', s.kind, PUBLIC)
                  for s in specs if s.sync == SYNC)
    return specs + twins


ACTS = _acts
