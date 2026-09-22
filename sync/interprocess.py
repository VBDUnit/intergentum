# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Межпроцессный этаж: замки и сигналы с heartbeat (арх 006 §3 «Межпроцессный этаж»; навык §5.6).

Обязательное свойство конструкции: multiprocessing-примитивы ОС при смерти держателя НЕ отпускает —
зависший замок мёртвого процесса вечен. Поэтому каждый замок несёт heartbeat (pid держателя +
монотонная метка) в разделяемой памяти, а ожидание на каждом кванте проверяет живость держателя по
pid — это часть конструкции, не опция. Правило реакции на мёртвого держателя:
- **исключительный держатель** (мьютекс, писатель RW) мёртв → замок восстанавливается (heartbeat
  стёрт, семафор отпущен), а ТЕКУЩИЙ ожидающий получает `DeadHolderError` с pid: защищённое состояние
  могло остаться недописанным, и молча продолжить — значит скрыть это; следующий захват проходит;
- **разделяемый держатель** (читатель RW, разрешение семафора) мёртв → слот выметается, разрешение
  возвращается, ожидание продолжается: чужое чтение ничего не портит.

Объекты передаются дочерним процессам при спавне (аргументами `Process`): внутри — `multiprocessing`
примитивы контекста и `RawValue`/`RawArray` в разделяемой памяти, они переезжают именно так и только
так. Файловый замок — единственный, который ОС отпускает сама (heartbeat не нужен); Windows-вариант —
только эксклюзивный. Платформенные ветки (`fcntl`/`msvcrt`, `/proc`/`ctypes`) — норма.

Многопоточность/процессность: все переходы состояния — под общим `multiprocessing`-замком `_meta`
(держится микросекунды: две записи в память). Окно «семафор взят, heartbeat ещё не записан» — pid 0 —
единственное место, где смерть держателя неотличима от «только что взял»; см. отчёт захода.
"""
import multiprocessing
import os
import sys
import time

from sync import settings
from sync.base import LEVEL_DEFAULT, WaitablePrimitive, validate_sanity
from sync.errors import DeadHolderError, LockUpgradeError, SemaphoreOverflowError
from sync.locks import _Held

#: Слотов читателей у `InterprocessReadWriteLock` по умолчанию: комнаты и воркеры системы — десятки
#: процессов, 64 — с запасом на порядок; слоты фиксированы, потому что разделяемая память не растёт.
DEFAULT_MAX_READERS = 64
#: Слотов ожидающих писателей: писатель обычно один-два (кластер переменных), 16 — запас.
DEFAULT_MAX_WAITING_WRITERS = 16
#: Шаг опроса файлового замка: у `flock`/`locking` нет ожидания с таймаутом — опрашиваем раз в 1 мс
#: (минимальный сон, который планировщик честно выдерживает).
FILE_LOCK_POLL = 0.001

if sys.platform == 'win32':
    import ctypes
    import msvcrt

    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _STILL_ACTIVE = 259
    _ERROR_INVALID_PARAMETER = 87

    def pid_alive(pid):
        """Жив ли процесс с таким pid (Windows: открыть процесс и спросить код выхода)."""
        if pid <= 0:
            return False
        if pid == os.getpid():
            return True
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            # Доступ запрещён — процесс есть; «неверный параметр» — такого pid нет.
            return kernel32.GetLastError() != _ERROR_INVALID_PARAMETER
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return True
            return code.value == _STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
else:
    import fcntl

    def pid_alive(pid):
        """Жив ли процесс с таким pid (POSIX: сигнал 0; на Linux зомби считается мёртвым по /proc)."""
        if pid <= 0:
            return False
        if pid == os.getpid():
            return True
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        try:
            with open(f'/proc/{pid}/stat', 'rb') as handle:
                stat = handle.read()
        except OSError:
            return True
        # Поле состояния — сразу после закрывающей скобки имени команды; 'Z' — зомби.
        state = stat.rsplit(b')', 1)[-1].split()
        return not (state and state[0] == b'Z')


def _context(context):
    return context if context is not None else multiprocessing.get_context()


class _InterprocessBase(WaitablePrimitive):
    heavy = True

    def __getstate__(self):
        state = dict(self.__dict__)
        state['_history'] = None
        state['_last_acquired'] = None
        state['_waiting'] = 0
        return state

    def __setstate__(self, state):
        self.__dict__.update(state)


class InterprocessMutex(_InterprocessBase):
    """Мьютекс дочерних процессов над `multiprocessing.Lock` с heartbeat держателя."""

    kind = 'InterprocessMutex'
    is_lock = True

    def __init__(self, name=None, *, context=None, level=LEVEL_DEFAULT, spin=None, quantum=None):
        super().__init__(name, level=level, spin=spin, quantum=quantum)
        ctx = _context(context)
        self._lock = ctx.Lock()
        self._meta = ctx.Lock()
        self._holder = ctx.RawValue('q', 0)
        self._mark = ctx.RawValue('d', 0.0)

    def holder_pid(self):
        return int(self._holder.value)

    def holder_alive(self):
        """Живость держателя по pid из heartbeat; без держателя — `False`."""
        pid = self.holder_pid()
        return pid != 0 and pid_alive(pid)

    def _holder_info(self):
        pid = self.holder_pid()
        return f'процесс pid {pid} ({"жив" if pid_alive(pid) else "МЁРТВ"})' if pid else None

    def _holder_threads(self):
        return ()

    def _write_heartbeat(self, pid):
        with self._meta:
            self._holder.value = pid
            self._mark.value = time.monotonic() if pid else 0.0

    def _recover_dead_holder(self):
        """Держатель мёртв → под `_meta` перепроверить и отпустить замок за него; вернуть его pid или 0."""
        pid = self.holder_pid()
        if pid == 0 or pid_alive(pid):
            return 0
        with self._meta:
            if int(self._holder.value) != pid:
                return 0
            self._holder.value = 0
            self._mark.value = 0.0
            self._lock.release()
        return pid

    def _try_once(self, timeout):
        acquired = self._lock.acquire(timeout=timeout) if timeout > 0 else self._lock.acquire(block=False)
        if acquired:
            self._write_heartbeat(os.getpid())
            return True
        dead = self._recover_dead_holder()
        if dead:
            raise DeadHolderError(self._name, elapsed=0.0, quanta=0, holder=f'процесс pid {dead} (МЁРТВ)',
                                  reason=f'держатель pid {dead} мёртв; замок восстановлен, следующий захват пройдёт')
        return False

    def acquire(self, sanity, quantum=None):
        validate_sanity(sanity)
        if not self._try_once(0):
            self._wait(sanity, quantum, self._try_once)
        self._on_acquired(_debug_mode())

    def try_acquire(self):
        if self._try_once(0):
            self._on_acquired(_debug_mode())
            return True
        return False

    def release(self):
        if self.holder_pid() != os.getpid():
            raise RuntimeError(f'release «{self._name}» не держателем: держит {self._holder_info()}, '
                               f'отпускает pid {os.getpid()}')
        self._write_heartbeat(0)
        self._on_released()
        self._lock.release()

    def held(self, sanity, quantum=None):
        return _Held(self, sanity, quantum, self.acquire, self.release)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['holder_pid'] = self.holder_pid()
        snapshot['holder_mark'] = float(self._mark.value)
        return snapshot


class InterprocessSemaphore(_InterprocessBase):
    """Bounded-семафор дочерних процессов; каждое разрешение — слот (pid + метка); мёртвые выметаются."""

    kind = 'InterprocessSemaphore'

    def __init__(self, count, name=None, *, context=None, spin=None, quantum=None):
        if not isinstance(count, int) or count < 1:
            raise ValueError(f'счётчик семафора — целое ≥ 1, получено {count!r}')
        super().__init__(name, spin=spin, quantum=quantum)
        ctx = _context(context)
        self._count = count
        self._semaphore = ctx.BoundedSemaphore(count)
        self._meta = ctx.Lock()
        self._pids = ctx.RawArray('q', count)
        self._marks = ctx.RawArray('d', count)

    def holder_pids(self):
        return tuple(int(pid) for pid in self._pids if pid)

    def _holder_info(self):
        pids = self.holder_pids()
        return 'держат pid: ' + ', '.join(map(str, pids)) if pids else None

    def _claim_slot(self, pid):
        with self._meta:
            for index in range(self._count):
                if self._pids[index] == 0:
                    self._pids[index] = pid
                    self._marks[index] = time.monotonic()
                    return
        raise RuntimeError(f'семафор «{self._name}»: разрешение получено, а свободного слота нет — '
                           f'нарушен инвариант «слотов = разрешений»')

    def _release_slot(self, pid):
        with self._meta:
            for index in range(self._count):
                if self._pids[index] == pid:
                    self._pids[index] = 0
                    self._marks[index] = 0.0
                    return True
        return False

    def sweep_dead(self):
        """Вымести слоты мёртвых держателей, вернув их разрешения; вернуть число выметенных."""
        swept = 0
        with self._meta:
            for index in range(self._count):
                pid = int(self._pids[index])
                if pid and not pid_alive(pid):
                    self._pids[index] = 0
                    self._marks[index] = 0.0
                    self._semaphore.release()
                    swept += 1
        return swept

    def _try_once(self, timeout):
        acquired = (self._semaphore.acquire(timeout=timeout) if timeout > 0
                    else self._semaphore.acquire(block=False))
        if acquired:
            self._claim_slot(os.getpid())
            return True
        if self.sweep_dead():
            acquired = self._semaphore.acquire(block=False)
            if acquired:
                self._claim_slot(os.getpid())
                return True
        return False

    def acquire(self, sanity, quantum=None):
        validate_sanity(sanity)
        if not self._try_once(0):
            self._wait(sanity, quantum, self._try_once)
        self._on_acquired(_debug_mode())

    def try_acquire(self):
        if self._try_once(0):
            self._on_acquired(_debug_mode())
            return True
        return False

    def release(self):
        if not self._release_slot(os.getpid()):
            raise SemaphoreOverflowError(
                f'release «{self._name}» процессом pid {os.getpid()}, который разрешения не держит')
        self._semaphore.release()

    def held(self, sanity, quantum=None):
        return _Held(self, sanity, quantum, self.acquire, self.release)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['holder_pids'] = self.holder_pids()
        snapshot['count'] = self._count
        return snapshot


class InterprocessManualResetEvent(_InterprocessBase):
    """Событие дочерних процессов над `multiprocessing.Event`; heartbeat — pid владельца (кто обязан взвести).

    Ожидание кончается ошибкой, если владелец мёртв, а событие не взведено: сигнала уже не будет.
    Владелец по умолчанию — создатель; `set_owner(pid)`/`adopt()` меняют его.
    """

    kind = 'InterprocessManualResetEvent'

    def __init__(self, name=None, *, context=None, owner_pid=None, spin=None, quantum=None):
        super().__init__(name, spin=spin, quantum=quantum)
        ctx = _context(context)
        self._event = ctx.Event()
        self._owner = ctx.RawValue('q', owner_pid if owner_pid is not None else os.getpid())
        self._mark = ctx.RawValue('d', 0.0)

    def owner_pid(self):
        return int(self._owner.value)

    def set_owner(self, pid):
        self._owner.value = int(pid)

    def adopt(self):
        self._owner.value = os.getpid()

    def _holder_info(self):
        pid = self.owner_pid()
        return f'владелец pid {pid} ({"жив" if pid_alive(pid) else "МЁРТВ"})' if pid else None

    def _try_once(self, timeout):
        if self._event.wait(timeout) if timeout > 0 else self._event.is_set():
            return True
        owner = self.owner_pid()
        if owner and not pid_alive(owner):
            raise DeadHolderError(self._name, elapsed=0.0, quanta=0, holder=self._holder_info(),
                                  what='ожидание события',
                                  reason=f'владелец события pid {owner} мёртв, взвести его некому')
        return False

    def wait(self, sanity, quantum=None):
        validate_sanity(sanity)
        if not self._event.is_set():
            self._wait(sanity, quantum, self._try_once, what='ожидание события')

    def try_wait(self):
        return self._event.is_set()

    def set(self):
        self._mark.value = time.monotonic()
        self._event.set()

    def clear(self):
        self._event.clear()

    def is_set(self):
        return self._event.is_set()

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update(is_set=self._event.is_set(), owner_pid=self.owner_pid(), mark=float(self._mark.value))
        return snapshot


class InterprocessReadWriteLock(_InterprocessBase):
    """RW-замок на разделяемой памяти: слот писателя + слоты ожидающих писателей + слоты читателей.

    Каждый слот — pid + heartbeat; предпочтение писателя; мёртвые читатели и ожидающие писатели
    выметаются на каждом кванте; мёртвый активный писатель — восстановление + `DeadHolderError`
    текущему ожидающему. Реентерабельность и запрет upgrade — по процессу (слот один на процесс).
    """

    kind = 'InterprocessReadWriteLock'
    is_lock = True

    def __init__(self, name=None, *, context=None, max_readers=DEFAULT_MAX_READERS,
                 max_waiting_writers=DEFAULT_MAX_WAITING_WRITERS, level=LEVEL_DEFAULT, spin=None, quantum=None):
        super().__init__(name, level=level, spin=spin, quantum=quantum)
        ctx = _context(context)
        self._max_readers = max_readers
        self._max_waiting = max_waiting_writers
        self._meta = ctx.Lock()
        self._condition = ctx.Condition(self._meta)
        self._writer = ctx.RawValue('q', 0)
        self._writer_mark = ctx.RawValue('d', 0.0)
        self._write_depth = 0                       # локально процессу: глубина входа писателя
        self._read_depth = 0                        # локально процессу: глубина входа читателя
        self._waiting_writers = ctx.RawArray('q', max_waiting_writers)
        self._readers = ctx.RawArray('q', max_readers)
        self._reader_marks = ctx.RawArray('d', max_readers)

    # --- состояние (под self._meta) ---

    def _sweep_locked(self):
        """Вымести мёртвых читателей и ожидающих писателей; вернуть pid мёртвого активного писателя или 0."""
        for index in range(self._max_readers):
            pid = int(self._readers[index])
            if pid and not pid_alive(pid):
                self._readers[index] = 0
                self._reader_marks[index] = 0.0
        for index in range(self._max_waiting):
            pid = int(self._waiting_writers[index])
            if pid and not pid_alive(pid):
                self._waiting_writers[index] = 0
        writer = int(self._writer.value)
        if writer and not pid_alive(writer):
            self._writer.value = 0
            self._writer_mark.value = 0.0
            self._condition.notify_all()
            return writer
        return 0

    def _live_readers(self):
        return [int(pid) for pid in self._readers if pid]

    def _live_waiting_writers(self):
        return [int(pid) for pid in self._waiting_writers if pid]

    def _free_slot(self, array):
        for index in range(len(array)):
            if array[index] == 0:
                return index
        return -1

    def _wait_locked(self, predicate, timeout):
        """Под `_meta`: дождаться предиката не дольше `timeout`, выметая мёртвых на каждом пробуждении."""
        dead_writer = self._sweep_locked()
        if dead_writer:
            raise DeadHolderError(self._name, elapsed=0.0, quanta=0, holder=f'писатель pid {dead_writer} (МЁРТВ)',
                                  reason=f'писатель pid {dead_writer} мёртв; замок восстановлен, следующий захват пройдёт')
        if predicate():
            return True
        if timeout <= 0:
            return False
        stop_at = time.monotonic() + timeout
        while True:
            remaining = stop_at - time.monotonic()
            if remaining <= 0:
                return False
            self._condition.wait(remaining)
            dead_writer = self._sweep_locked()
            if dead_writer:
                raise DeadHolderError(self._name, elapsed=0.0, quanta=0, holder=f'писатель pid {dead_writer} (МЁРТВ)',
                                      reason=f'писатель pid {dead_writer} мёртв; замок восстановлен, следующий захват пройдёт')
            if predicate():
                return True

    # --- read ---

    def _can_read(self, me):
        return (int(self._writer.value) == me
                or (int(self._writer.value) == 0 and not self._live_waiting_writers()
                    and self._free_slot(self._readers) >= 0))

    def _try_read_once(self, timeout):
        me = os.getpid()
        with self._meta:
            if self._read_depth > 0:
                self._read_depth += 1
                return True
            if self._wait_locked(lambda: self._can_read(me), timeout):
                if int(self._writer.value) != me:
                    index = self._free_slot(self._readers)
                    self._readers[index] = me
                    self._reader_marks[index] = time.monotonic()
                self._read_depth += 1
                return True
            return False

    def acquire_read(self, sanity, quantum=None):
        validate_sanity(sanity)
        if not self._try_read_once(0):
            self._wait(sanity, quantum, self._try_read_once, what='захват на чтение')
        self._on_acquired(_debug_mode())

    def try_acquire_read(self):
        if self._try_read_once(0):
            self._on_acquired(_debug_mode())
            return True
        return False

    def release_read(self):
        me = os.getpid()
        with self._meta:
            if self._read_depth <= 0:
                raise RuntimeError(f'release_read «{self._name}» процессом pid {me}, не держащим read')
            self._read_depth -= 1
            if self._read_depth == 0 and int(self._writer.value) != me:
                for index in range(self._max_readers):
                    if self._readers[index] == me:
                        self._readers[index] = 0
                        self._reader_marks[index] = 0.0
                        break
            self._condition.notify_all()
        self._on_released()

    # --- write ---

    def _refuse_upgrade(self, me):
        if self._read_depth > 0 and int(self._writer.value) != me:
            raise LockUpgradeError(f'upgrade read→write «{self._name}» запрещён: процесс pid {me} держит read; '
                                   f'отпусти read и бери write сразу (арх 006 §3)')

    def _can_write(self, me):
        writer = int(self._writer.value)
        return writer == me or (writer == 0 and not self._live_readers())

    def _try_write_once(self, timeout):
        me = os.getpid()
        with self._meta:
            if self._wait_locked(lambda: self._can_write(me), timeout):
                self._writer.value = me
                self._writer_mark.value = time.monotonic()
                self._write_depth += 1
                return True
            return False

    def acquire_write(self, sanity, quantum=None):
        validate_sanity(sanity)
        me = os.getpid()
        with self._meta:
            self._refuse_upgrade(me)
        if self._try_write_once(0):
            self._on_acquired(_debug_mode())
            return
        with self._meta:
            index = self._free_slot(self._waiting_writers)
            if index < 0:
                raise RuntimeError(f'«{self._name}»: все {self._max_waiting} слотов ожидающих писателей заняты')
            self._waiting_writers[index] = me
        try:
            self._wait(sanity, quantum, self._try_write_once, what='захват на запись')
        finally:
            with self._meta:
                for slot in range(self._max_waiting):
                    if self._waiting_writers[slot] == me:
                        self._waiting_writers[slot] = 0
                        break
                self._condition.notify_all()
        self._on_acquired(_debug_mode())

    def try_acquire_write(self):
        with self._meta:
            self._refuse_upgrade(os.getpid())
        if self._try_write_once(0):
            self._on_acquired(_debug_mode())
            return True
        return False

    def release_write(self):
        me = os.getpid()
        with self._meta:
            if int(self._writer.value) != me:
                raise RuntimeError(f'release_write «{self._name}» не писателем: держит {self._holder_info()}, '
                                   f'отпускает pid {me}')
            self._write_depth -= 1
            if self._write_depth == 0:
                self._writer.value = 0
                self._writer_mark.value = 0.0
            self._condition.notify_all()
        self._on_released()

    # --- вопросы и снимки ---

    def writer_pid(self):
        return int(self._writer.value)

    def reader_pids(self):
        return tuple(self._live_readers())

    def sweep_dead(self):
        with self._meta:
            return self._sweep_locked()

    def _holder_info(self):
        writer = int(self._writer.value)
        if writer:
            return f'писатель pid {writer} ({"жив" if pid_alive(writer) else "МЁРТВ"})'
        readers = self._live_readers()
        return 'читатели pid: ' + ', '.join(map(str, readers)) if readers else None

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update(writer_pid=self.writer_pid(), reader_pids=self.reader_pids(),
                        waiting_writer_pids=tuple(self._live_waiting_writers()))
        return snapshot


class FileLock(WaitablePrimitive):
    """Файловый замок независимых процессов (`fcntl.flock` / `msvcrt.locking`): ОС отпускает сама.

    Не реентерабелен; на Windows — только эксклюзивный. Ожидание — опрос раз в `FILE_LOCK_POLL` внутри
    кванта (у ОС нет ожидания с таймаутом), дальше — Правило 3 как у всех.
    """

    kind = 'FileLock'
    is_lock = True
    heavy = True

    def __init__(self, path, name=None, *, level=LEVEL_DEFAULT, quantum=None):
        super().__init__(name if name is not None else f'FileLock({path})', level=level, spin=0, quantum=quantum)
        self._path = os.fspath(path)
        self._fd = -1
        self._held = False

    @property
    def path(self):
        return self._path

    def _lock_nb(self):
        if self._fd < 0:
            self._fd = os.open(self._path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            if sys.platform == 'win32':
                msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(self._fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        self._held = True
        return True

    def _try_once(self, timeout):
        if self._lock_nb():
            return True
        if timeout <= 0:
            return False
        stop_at = time.monotonic() + timeout
        while time.monotonic() < stop_at:
            time.sleep(FILE_LOCK_POLL)
            if self._lock_nb():
                return True
        return False

    def _holder_info(self):
        return f'pid {os.getpid()}' if self._held else f'другой процесс (файл {self._path})'

    def acquire(self, sanity, quantum=None):
        validate_sanity(sanity)
        if not self._try_once(0):
            self._wait(sanity, quantum, self._try_once)
        self._on_acquired(_debug_mode())

    def try_acquire(self):
        if self._try_once(0):
            self._on_acquired(_debug_mode())
            return True
        return False

    def release(self):
        if not self._held:
            raise RuntimeError(f'release «{self._name}»: замок не взят')
        self._held = False
        try:
            if sys.platform == 'win32':
                msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
            self._fd = -1
        self._on_released()

    def held(self, sanity, quantum=None):
        return _Held(self, sanity, quantum, self.acquire, self.release)


def _debug_mode():
    return settings.current().debug
