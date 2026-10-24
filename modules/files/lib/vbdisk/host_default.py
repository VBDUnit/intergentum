# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""
DefaultHost — дверь хоста по умолчанию на чистом stdlib.

Это ЕДИНСТВЕННЫЙ файл пакета, который трогает мир напрямую (разделяемая память,
mlock, /proc/meminfo, ctypes, threading, multiprocessing, os.urandom, time).
Грузится только лениво из host.get_host(), когда хозяин не подставил свою дверь.

Ссылки на функции ОС привязываются при импорте модуля (_urandom, _mmap, …):
дверь продолжает работать, даже если кто-то потом подменит os.urandom и т.п.
(этим пользуется тест «вне двери к миру никто не ходит»).

Что умеет и чего НЕ умеет (честно):
  * Сегменты: POSIX — _posixshmem.shm_open + ftruncate + mmap, без resource_tracker
    (обход bpo-38119: сегмент не удаляется при выходе первого процесса); Windows —
    именованная секция pagefile (mmap tagname), unlink — no-op (ОС освобождает
    секцию с последним хэндлом). Подключение по имени работает из ЛЮБОГО процесса.
  * Замки: writer-preferring RW-лок на multiprocessing.Condition + три счётчика
    в собственном крошечном именованном сегменте разделяемой памяти (тем же
    _shm_open/_mmap, что и сегменты дисков). ТОЛЬКО ДЛЯ ДЕТЕЙ: fork-ребёнок наследует реестр
    замков сам; spawn-ребёнку дверь передают аргументом Process и он делает
    vbdisk.set_host(host). Посторонний (независимо запущенный) процесс найти замок
    по имени НЕ может — для этого нужна дверь с замками по имени (см. тестовую
    tests/named_lock_host.py). Мёртвого держателя этот замок НЕ переживает: умер
    писатель — замок занят до истечения таймаута у всех ждущих (LockError).
  * mlock/VirtualLock через ctypes; RAM — /proc/meminfo, GlobalMemoryStatusEx,
    sysctl (macOS), sysconf.
"""

import builtins
import ctypes
import hashlib
import multiprocessing
import os
import sys
import threading
import time
import mmap

from .errors import LockError

_IS_WIN = sys.platform == "win32"
_PLATFORM = sys.platform

if not _IS_WIN:
    import _posixshmem  # приватный C-модуль CPython, есть на всех POSIX-сборках
    _shm_open = _posixshmem.shm_open
    _shm_unlink = _posixshmem.shm_unlink

# привязка ссылок на мир в момент импорта (см. докстроку модуля)
_open = builtins.open
_urandom = os.urandom
_time = time.time
_monotonic = time.monotonic
_mmap = mmap.mmap
_ftruncate = os.ftruncate
_fstat = os.fstat
_close = os.close

# сколько ждём внутренний замок Condition при release_* (он держится мгновенно;
# дольше — значит процесс умер прямо внутри правки счётчиков)
_INNER_RELEASE_TIMEOUT = 60.0


# =====================================================================
#  Сегменты разделяемой памяти
# =====================================================================

def _posix_name(name):
    return name if name.startswith("/") else "/" + name


def _win_kernel32():
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenFileMappingW.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_wchar_p]
    k32.OpenFileMappingW.restype = ctypes.c_void_p
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.restype = ctypes.c_int
    return k32


def _win_section_exists(name):
    """Есть ли уже именованная секция (mmap tagname молча открыл бы существующую)."""
    k32 = _win_kernel32()
    FILE_MAP_READ = 0x0004
    h = k32.OpenFileMappingW(FILE_MAP_READ, 0, name)
    if h:
        k32.CloseHandle(h)
        return True
    return False


def _segment_create(name, size):
    if _IS_WIN:
        if _win_section_exists(name):
            raise FileExistsError("segment %r already exists" % name)
        return _mmap(-1, size, tagname=name, access=mmap.ACCESS_WRITE)
    fd = _shm_open(_posix_name(name), os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
    try:
        _ftruncate(fd, size)
        return _mmap(fd, size)
    finally:
        _close(fd)  # отображение живёт и после закрытия fd


def _segment_attach(name, size):
    if _IS_WIN:
        if size is None:
            raise ValueError("Windows needs the segment size to attach (pass size=)")
        if not _win_section_exists(name):
            raise FileNotFoundError("segment %r not found" % name)
        return _mmap(-1, size, tagname=name, access=mmap.ACCESS_WRITE)
    fd = _shm_open(_posix_name(name), os.O_RDWR, 0o600)
    try:
        actual = _fstat(fd).st_size
        if size is not None and size > actual:
            raise ValueError("segment %r is %d bytes, expected at least %d"
                             % (name, actual, size))
        return _mmap(fd, actual)
    finally:
        _close(fd)


def _segment_unlink(name):
    if _IS_WIN:
        return
    try:
        _shm_unlink(_posix_name(name))
    except FileNotFoundError:
        pass   # уже удалён — идемпотентно


# =====================================================================
#  RAM
# =====================================================================

def _linux_meminfo():
    avail = total = None
    try:
        with _open("/proc/meminfo", "r") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    avail = int(line.split()[1]) * 1024  # kB -> байты
                elif line.startswith("MemTotal:"):
                    total = int(line.split()[1]) * 1024
                if avail is not None and total is not None:
                    break
    except OSError:
        return None, None   # нет procfs (контейнер/чужая ОС) — «неизвестно»
    return avail, total


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def _windows_meminfo():
    stat = _MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
        return int(stat.ullAvailPhys), int(stat.ullTotalPhys)
    return None, None


def _sysctl_uint64(name):
    libc = ctypes.CDLL(None, use_errno=True)
    val = ctypes.c_uint64(0)
    size = ctypes.c_size_t(ctypes.sizeof(val))
    rc = libc.sysctlbyname(name.encode(), ctypes.byref(val), ctypes.byref(size), None, 0)
    return int(val.value) if rc == 0 else None


def _darwin_meminfo():
    total = _sysctl_uint64("hw.memsize")
    avail = None
    free_pages = _sysctl_uint64("vm.page_free_count")
    if free_pages is not None:
        avail = free_pages * os.sysconf("SC_PAGE_SIZE")
    return avail, total


def _posix_sysconf_meminfo():
    try:
        page = os.sysconf("SC_PAGE_SIZE")
        total = os.sysconf("SC_PHYS_PAGES") * page
    except (ValueError, OSError):
        return None, None   # sysconf не знает этих имён на этой ОС
    try:
        avail = os.sysconf("SC_AVPHYS_PAGES") * page
    except (ValueError, OSError):
        avail = None
    return avail, total


def _meminfo():
    if _PLATFORM.startswith("linux"):
        return _linux_meminfo()
    if _IS_WIN:
        return _windows_meminfo()
    if _PLATFORM == "darwin":
        return _darwin_meminfo()
    return _posix_sysconf_meminfo()


# =====================================================================
#  mlock / VirtualLock
# =====================================================================

class _MemoryLocker:
    """Лок страниц буфера в физической RAM. Определяет наличие вызова в ОС один раз."""

    def __init__(self):
        self._kind = None
        if _IS_WIN:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.VirtualLock.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
            k32.VirtualLock.restype = ctypes.c_int
            k32.VirtualUnlock.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
            k32.VirtualUnlock.restype = ctypes.c_int
            self._k32 = k32
            self._kind = "windows"
        else:
            libc = ctypes.CDLL(None, use_errno=True)
            fn = getattr(libc, "mlock", None)
            if fn is not None:
                libc.mlock.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
                libc.mlock.restype = ctypes.c_int
                libc.munlock.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
                libc.munlock.restype = ctypes.c_int
                self._libc = libc
                self._kind = "posix"

    @staticmethod
    def _addr(buffer):
        # буфер сегмента выровнен по странице; временный c_char отпускает экспорт сразу
        return ctypes.addressof(ctypes.c_char.from_buffer(buffer))

    def lock(self, buffer):
        if self._kind is None:
            return False, "memory locking is not supported on this OS"
        addr, size = self._addr(buffer), len(buffer)
        if self._kind == "posix":
            if self._libc.mlock(ctypes.c_void_p(addr), ctypes.c_size_t(size)) == 0:
                return True, None
            err = ctypes.get_errno()
            return False, "mlock errno=%d (%s)" % (err, os.strerror(err))
        if self._k32.VirtualLock(ctypes.c_void_p(addr), ctypes.c_size_t(size)) != 0:
            return True, None
        return False, "VirtualLock GetLastError=%d" % ctypes.get_last_error()

    def unlock(self, buffer):
        if self._kind is None:
            return
        addr, size = self._addr(buffer), len(buffer)
        if self._kind == "posix":
            self._libc.munlock(ctypes.c_void_p(addr), ctypes.c_size_t(size))
        else:
            self._k32.VirtualUnlock(ctypes.c_void_p(addr), ctypes.c_size_t(size))


# =====================================================================
#  Замки
# =====================================================================

_COUNTERS_SIZE = 16          # 3× i32 (readers, writers_waiting, writer_active) + запас


def _counters_segment_name(lock_name):
    # короткое детерминированное имя (лимит POSIX-имён на macOS — 31 символ)
    return "vbl_" + hashlib.sha256(lock_name.encode("utf-8")).hexdigest()[:20]


def _counters_create(seg_name):
    try:
        return _segment_create(seg_name, _COUNTERS_SIZE)
    except FileExistsError:
        # осиротевший сегмент от упавшего процесса с тем же именем диска: живого
        # диска с этим именем нет (его сегмент только что создан эксклюзивно)
        _segment_unlink(seg_name)
        return _segment_create(seg_name, _COUNTERS_SIZE)


class _CondRWLock:
    """Writer-preferring RW-лок между процессами-детьми: multiprocessing.Condition —
    гейт + засыпание (без busy-wait), три счётчика (readers, writers_waiting,
    writer_active) — в именованном мини-сегменте разделяемой памяти. Исключает и
    потоки одного процесса: счётчики общие, правка — под внутренним замком
    Condition. Пиклится только при запуске дочернего процесса (так устроены
    примитивы multiprocessing): ребёнок получает Condition и имя сегмента
    счётчиков, к которому подключается сам."""

    _R, _W, _A = 0, 1, 2

    def __init__(self, ctx, lock_name):
        self._cond = ctx.Condition()
        self._seg = _counters_segment_name(lock_name)
        self._map(_counters_create(self._seg))

    def _map(self, mm):
        self._mm = mm
        self._st = memoryview(mm)[:12].cast("i")

    def __getstate__(self):
        return {"cond": self._cond, "seg": self._seg}

    def __setstate__(self, state):
        self._cond = state["cond"]
        self._seg = state["seg"]
        self._map(_segment_attach(self._seg, _COUNTERS_SIZE))

    def dispose(self, unlink, unmap=True):
        """Отпустить отображение счётчиков; unlink — удалить сегмент (владелец).
        unmap=False — только отвязать имя: другие объекты дисков ЭТОГО процесса
        могут ещё держать тот же замок (они получат VolumeGone от либы), отображение
        уйдёт вместе с последним из них."""
        if unmap:
            self._st.release()
            self._mm.close()
        if unlink:
            _segment_unlink(self._seg)

    def _enter(self, timeout):
        if not self._cond.acquire(True, timeout):
            raise TimeoutError("lock gate busy for %.3fs" % timeout)

    def acquire_read(self, timeout):
        deadline = _monotonic() + timeout
        self._enter(timeout)
        try:
            st = self._st
            while st[self._A] != 0 or st[self._W] != 0:
                rem = deadline - _monotonic()
                if rem <= 0:
                    raise TimeoutError("read lock not acquired in %.3fs" % timeout)
                self._cond.wait(rem)
            st[self._R] += 1
        finally:
            self._cond.release()

    def release_read(self):
        self._enter(_INNER_RELEASE_TIMEOUT)
        try:
            st = self._st
            if st[self._R] <= 0:
                raise LockError("release_read without a matching acquire_read")
            st[self._R] -= 1
            if st[self._R] == 0:
                self._cond.notify_all()
        finally:
            self._cond.release()

    def acquire_write(self, timeout):
        deadline = _monotonic() + timeout
        self._enter(timeout)
        try:
            st = self._st
            st[self._W] += 1
            try:
                while st[self._A] != 0 or st[self._R] != 0:
                    rem = deadline - _monotonic()
                    if rem <= 0:
                        raise TimeoutError("write lock not acquired in %.3fs" % timeout)
                    self._cond.wait(rem)
            finally:
                st[self._W] -= 1
                if st[self._W] == 0:
                    # мы могли держать читателей флагом ожидания — разбудить их
                    self._cond.notify_all()
            st[self._A] = 1
        finally:
            self._cond.release()

    def release_write(self):
        self._enter(_INNER_RELEASE_TIMEOUT)
        try:
            st = self._st
            if st[self._A] != 1:
                raise LockError("release_write without an active writer")
            st[self._A] = 0
            self._cond.notify_all()
        finally:
            self._cond.release()

    def close(self):
        # реестр двери держит замок до discard_rw_lock: повторный attach в этом же
        # процессе получит тот же объект; отображение счётчиков живёт до discard
        return None

    def state(self):
        """(readers, writers_waiting, writer_active) — для тестов/диагностики."""
        self._enter(_INNER_RELEASE_TIMEOUT)
        try:
            return tuple(self._st[:])
        finally:
            self._cond.release()


class _ThreadLock:
    def __init__(self):
        self._lock = threading.Lock()

    def acquire(self, timeout):
        if not self._lock.acquire(True, timeout):
            raise TimeoutError("thread lock not acquired in %.3fs" % timeout)

    def release(self):
        self._lock.release()


# =====================================================================
#  Дверь
# =====================================================================

class DefaultHost:
    """Дверь по умолчанию (stdlib). mp_context — контекст multiprocessing, в котором
    создаются замки (нужен, если детей запускают не методом по умолчанию:
    DefaultHost(multiprocessing.get_context("spawn"))). Конструктор ресурсов ОС не
    создаёт. Объект пиклится только при запуске дочернего процесса: так spawn-
    ребёнок получает замки, созданные родителем."""

    def __init__(self, mp_context=None):
        self._ctx_method = mp_context.get_start_method() if mp_context is not None else None
        self._init_runtime()
        self._locks = {}

    def _init_runtime(self):
        self._guard = threading.Lock()
        self._attached = set()      # сегменты, к которым ЭТОТ процесс подключился
        self._locker = None

    def __getstate__(self):
        with self._guard:
            return {"method": self._ctx_method, "locks": dict(self._locks)}

    def __setstate__(self, state):
        self._ctx_method = state["method"]
        self._init_runtime()
        self._locks = dict(state["locks"])

    def _context(self):
        if self._ctx_method is None:
            return multiprocessing.get_context()
        return multiprocessing.get_context(self._ctx_method)

    # --- сегменты ---

    def segment_create(self, name, size):
        buf = _segment_create(name, size)
        with self._guard:
            # этот процесс СОЗДАЛ сегмент с этим именем: замки диска здесь законно
            # новые, даже если раньше процесс подключался к прежнему диску с тем же
            # именем (пересоздание после destroy)
            self._attached.discard(name)
        return buf

    def segment_attach(self, name, size=None):
        buf = _segment_attach(name, size)
        with self._guard:
            self._attached.add(name)
        return buf

    def segment_close(self, buffer):
        buffer.close()

    def segment_unlink(self, name):
        _segment_unlink(name)

    # --- замки ---

    def make_rw_lock(self, name):
        with self._guard:
            lk = self._locks.get(name)
            if lk is not None:
                return lk
            owner = name.rsplit(".", 1)[0]
            if owner in self._attached:
                # процесс ПОДКЛЮЧИЛСЯ к чужому диску, а замка в реестре нет: создать
                # новый — значит молча не исключать никого. Отказ громкий.
                raise LockError(
                    "default host: lock %r is unknown in this process. The default "
                    "door only serves child processes: fork children inherit it, "
                    "spawn children must receive the parent's host object and call "
                    "vbdisk.set_host(host) before attach(). Independent processes need "
                    "a door with named locks." % name)
            lk = _CondRWLock(self._context(), name)
            self._locks[name] = lk
            return lk

    def discard_rw_lock(self, name):
        with self._guard:
            lk = self._locks.pop(name, None)
        if lk is not None:
            lk.dispose(unlink=True, unmap=False)

    def make_thread_lock(self):
        return _ThreadLock()

    # --- память ---

    def _get_locker(self):
        with self._guard:
            if self._locker is None:
                self._locker = _MemoryLocker()
            return self._locker

    def memory_lock(self, buffer):
        return self._get_locker().lock(buffer)

    def memory_unlock(self, buffer):
        self._get_locker().unlock(buffer)

    def ram_available(self):
        return _meminfo()[0]

    def ram_total(self):
        return _meminfo()[1]

    # --- случайность, время ---

    def random_bytes(self, n):
        return _urandom(n)

    def now_unix(self):
        return _time()

    # --- диагностика (не контракт) ---

    def rw_lock_state(self, name):
        """(readers, writers_waiting, writer_active) замка по имени или None."""
        with self._guard:
            lk = self._locks.get(name)
        return None if lk is None else lk.state()
