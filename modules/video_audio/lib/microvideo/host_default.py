# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Дверь хоста по умолчанию — на stdlib, для работы либы вне системы.

Единственный файл либы, который касается мира сам. Остальная либа ходит в мир
только через методы двери (контракт — host.py). Модуль не импортируется либой:
его подключает тот, кто ставит дверь:

    import microvideo
    from microvideo.host_default import DefaultHost
    microvideo.set_host(DefaultHost())

DefaultHost(native=True, audio=True, native_dir=None)
    native     — False: ядро Rust не грузить (вся работа на чистом Python);
    audio      — False: звук не подключать (microaudio не ищется);
    native_dir — папка бинарников ядра; по умолчанию <папка либы>/<имя>_native.
"""
import asyncio
import concurrent.futures
import concurrent.futures.process
import ctypes
import multiprocessing
import os
import pickle
import platform
import struct
import subprocess
import sys
import threading
from multiprocessing import shared_memory

from .host import HostError, set_host


# ═══ ФАЙЛЫ ════════════════════════════════════════════════════════════════
class _File:
    def __init__(self, path):
        self._f = open(path, "rb")
        self._lock = threading.Lock()
        self._f.seek(0, os.SEEK_END)
        self.size = self._f.tell()

    def read(self, offset, n):
        with self._lock:
            self._f.seek(offset)
            return self._f.read(n)

    def close(self):
        with self._lock:
            f, self._f = self._f, None
        if f is not None:
            f.close()


# ═══ НАТИВНОЕ ЯДРО ════════════════════════════════════════════════════════
_CTYPES = {
    "i8": ctypes.c_int8, "u8": ctypes.c_uint8,
    "i32": ctypes.c_int32, "u32": ctypes.c_uint32,
    "i64": ctypes.c_int64, "u64": ctypes.c_uint64,
    "size": ctypes.c_size_t, "ptr": ctypes.c_void_p,
}


def _address(obj, keep):
    """Адрес буфера для ядра. Объект, дающий адрес, остаётся в keep до конца вызова."""
    if obj is None:
        return None
    if isinstance(obj, bytes):
        p = ctypes.c_char_p(obj)
        keep.append(p)
        return ctypes.cast(p, ctypes.c_void_p).value
    if isinstance(obj, (list, tuple)):
        arr = (ctypes.c_void_p * len(obj))(*[_address(x, keep) for x in obj])
        keep.append(arr)
        return ctypes.addressof(arr)
    mv = memoryview(obj)
    n = mv.nbytes
    if mv.readonly:
        c = (ctypes.c_char * max(n, 1)).from_buffer_copy(mv.cast("B") if n else b"\0")
    else:
        if n == 0:
            return None
        c = (ctypes.c_char * n).from_buffer(mv)
    keep.append(c)
    keep.append(mv)
    return ctypes.addressof(c)


class _NativeFunction:
    __slots__ = ("_fn", "_ptrs")

    def __init__(self, fn, argcodes):
        self._fn = fn
        self._ptrs = tuple(i for i, c in enumerate(argcodes) if c == "ptr")

    def __call__(self, *args):
        if not self._ptrs:
            return self._fn(*args)
        keep = []
        a = list(args)
        for i in self._ptrs:
            a[i] = _address(a[i], keep)
        rc = self._fn(*a)
        del keep
        return rc


class _NativeCore:
    def __init__(self, dll, functions):
        for name, (res, argcodes) in functions.items():
            fn = getattr(dll, name)
            fn.argtypes = [_CTYPES[c] for c in argcodes]
            fn.restype = _CTYPES[res]
            setattr(self, name, _NativeFunction(fn, argcodes))


def _process_arch():
    m = platform.machine().lower()
    if m in ("amd64", "x86_64", "x64"):
        return "x86_64"
    if m in ("arm64", "aarch64"):
        return "aarch64"
    return m


def _binary_names(name):
    if sys.maxsize <= 2 ** 32:
        return []
    arch = _process_arch()
    if sys.platform == "win32":
        trips = {"x86_64": ["x86_64-pc-windows-msvc", "x86_64-pc-windows-gnu"],
                 "aarch64": ["aarch64-pc-windows-msvc"]}.get(arch, [])
        ext = ".dll"
    elif sys.platform == "darwin":
        trips = {"x86_64": ["x86_64-apple-darwin"],
                 "aarch64": ["aarch64-apple-darwin"]}.get(arch, [])
        ext = ".dylib"
    else:
        trips = {"x86_64": ["x86_64-unknown-linux-gnu", "x86_64-unknown-linux-musl"],
                 "aarch64": ["aarch64-unknown-linux-gnu",
                             "aarch64-unknown-linux-musl"]}.get(arch, [])
        ext = ".so"
    return ["%s-%s%s" % (name, t, ext) for t in trips]


def _load_core(folder, name, abi_version, functions):
    for fname in _binary_names(name):
        path = os.path.join(folder, fname)
        if not os.path.isfile(path):
            continue
        try:
            dll = ctypes.CDLL(path)
            dll.get_abi_version.argtypes = []
            dll.get_abi_version.restype = ctypes.c_uint32
            if dll.get_abi_version() != abi_version:
                return None
            return _NativeCore(dll, functions)
        except (OSError, AttributeError):
            return None
    return None


# ═══ ДОЧЕРНИЕ ПРОЦЕССЫ ═════════════════════════════════════════════════════
def _child_install(config):
    set_host(DefaultHost(**config))


def _child_run(config, target, args):
    _child_install(config)
    target(*args)


_CHANNEL = [None]


class _StdioChannel:
    def __init__(self, rfd, wfd):
        self._r = os.fdopen(rfd, "rb", buffering=0)
        self._w = os.fdopen(wfd, "wb", buffering=0)

    def read_exactly(self, n):
        out = bytearray()
        while len(out) < n:
            b = self._r.read(n - len(out))
            if not b:
                raise EOFError("parent closed the channel")
            out += b
        return bytes(out)

    def write(self, data):
        mv = memoryview(data)
        while mv:
            k = self._w.write(mv)
            mv = mv[k:]


def _stdio_child_main(config, target, args):
    # Вывод процесса принадлежит каналу. Всё, что напечатает чужой код, уходит в
    # поток ошибок, а не в протокол.
    rfd = os.dup(0)
    wfd = os.dup(1)
    os.dup2(2, 1)
    _CHANNEL[0] = _StdioChannel(rfd, wfd)
    _child_install(config)
    target(*args)


_BOOT = (
    "import sys, struct, pickle\n"
    "r = sys.stdin.buffer\n"
    "def frame():\n"
    "    n = struct.unpack('>Q', r.read(8))[0]\n"
    "    return r.read(n)\n"
    "sys.path[:0] = pickle.loads(frame())\n"
    "main, config, target, args = pickle.loads(frame())\n"
    "main(config, target, args)\n"
)


def _frame(obj):
    b = pickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL)
    return struct.pack(">Q", len(b)) + b


class _StdioProcess:
    def __init__(self, proc):
        self._p = proc

    async def write(self, data):
        self._p.stdin.write(data)
        await self._p.stdin.drain()

    async def read_exactly(self, n):
        try:
            return await self._p.stdout.readexactly(n)
        except asyncio.IncompleteReadError as e:
            raise EOFError("process closed its output") from e

    async def wait(self, timeout):
        if self._p.stdin is not None and not self._p.stdin.is_closing():
            self._p.stdin.close()
        try:
            return await asyncio.wait_for(self._p.wait(), timeout)
        except asyncio.TimeoutError:
            return None

    def kill(self):
        try:
            self._p.kill()
        except ProcessLookupError:
            pass


class _Process:
    def __init__(self, p):
        self._p = p

    def is_alive(self):
        return self._p.is_alive()

    def join(self, timeout):
        self._p.join(timeout)

    def terminate(self):
        self._p.terminate()


class _Block:
    __slots__ = ("_shm", "name", "buf")

    def __init__(self, shm):
        self._shm = shm
        self.name = shm.name
        self.buf = shm.buf

    def close(self):
        self.buf = None
        self._shm.close()

    def unlink(self):
        self._shm.unlink()


# ═══ ДВЕРЬ ═════════════════════════════════════════════════════════════════
class DefaultHost:
    """Дверь хоста на stdlib. Все методы контракта host.HostMethods."""

    def __init__(self, native=True, audio=True, native_dir=None):
        self._config = {"native": bool(native), "audio": bool(audio),
                        "native_dir": native_dir}
        self._lock = threading.Lock()
        self._cores = {}
        self._audio = []
        self._ctx = multiprocessing.get_context()
        self._spawn = multiprocessing.get_context("spawn")

    # файлы
    def file_open(self, path):
        return _File(os.fspath(path))

    # нативное ядро
    def native_core(self, name, abi_version, functions):
        if not self._config["native"]:
            return None
        key = (name, abi_version, tuple(sorted((k, v[0], tuple(v[1]))
                                               for k, v in functions.items())))
        with self._lock:
            if key not in self._cores:
                folder = self._config["native_dir"] or os.path.join(
                    os.path.dirname(os.path.abspath(__file__)), name + "_native")
                self._cores[key] = _load_core(folder, name, abi_version, functions)
            return self._cores[key]

    # звук
    def audio_library(self):
        if not self._config["audio"]:
            return None
        with self._lock:
            if not self._audio:
                # microaudio — пакетом или одним собранным файлом (audiocodec.py)
                try:
                    import microaudio as lib
                except ImportError:
                    try:
                        import audiocodec as lib
                    except ImportError:
                        lib = None
                self._audio.append(lib)
            return self._audio[0]

    # машина
    def cpu_count(self):
        return max(1, os.cpu_count() or 1)

    # общая память
    def shm_create(self, size):
        return _Block(shared_memory.SharedMemory(create=True, size=max(int(size), 1)))

    def shm_attach(self, name):
        return _Block(shared_memory.SharedMemory(name=name))

    # синхронизация
    def shared_ints(self, n):
        return self._ctx.Array("i", max(int(n), 1))

    def condition(self):
        return self._ctx.Condition()

    def pipe(self):
        return self._ctx.Pipe(duplex=False)

    # процессы
    def process_start(self, target, args):
        p = self._ctx.Process(target=_child_run, args=(self._config, target, tuple(args)),
                              daemon=True)
        p.start()
        return _Process(p)

    def parallel_map(self, target, tasks, workers):
        tasks = list(tasks)
        try:
            with concurrent.futures.ProcessPoolExecutor(
                    max_workers=max(1, int(workers)), mp_context=self._spawn,
                    initializer=_child_install, initargs=(self._config,)) as ex:
                return list(ex.map(target, tasks))
        except concurrent.futures.process.BrokenProcessPool as e:
            raise OSError("worker process ended abruptly: %s" % e) from e

    async def stdio_process_start(self, target, args):
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-c", _BOOT,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        p = _StdioProcess(proc)
        await p.write(_frame(list(sys.path)) +
                      _frame((_stdio_child_main, self._config, target, tuple(args))))
        return p

    def stdio_channel(self):
        ch = _CHANNEL[0]
        if ch is None:
            raise HostError("stdio_channel() outside a process started by stdio_process_start")
        return ch
