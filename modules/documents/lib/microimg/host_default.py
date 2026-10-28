# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""The default host door: plain stdlib. Used when the host gave no door of its own
(the library's tests, ordinary Python, a script sandbox). Loaded lazily, on the
first call that needs the world -- never at import of the library.

This is the ONLY file of the library that touches the world: files, the
environment, the platform, the clock, worker processes, locks and the native
binary. Its contract is host.HostMethods.
"""

import atexit
import ctypes
import os
import platform as _platform
import stat
import sys
import threading
import time
import concurrent.futures as _cf
import multiprocessing as _mp
from concurrent.futures.process import BrokenProcessPool

from . import host as _host

_PKG_DIR = os.path.dirname(os.path.abspath(__file__))


# =============================================================================
# Files
# =============================================================================
class _FileHandle:
    """An open regular file: size + positional reads."""
    __slots__ = ("_f", "size", "mtime_ns")

    def __init__(self, f, size, mtime_ns):
        self._f = f
        self.size = size
        self.mtime_ns = mtime_ns

    def read_at(self, offset, n):
        self._f.seek(offset)
        return self._f.read(n)

    def close(self):
        self._f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def _os_font_dirs():
    out = []
    env = os.environ.get("MICROIMG_FONT_DIRS")
    if env:
        out.extend(p for p in env.split(os.pathsep) if p)
    home = os.path.expanduser("~")
    if sys.platform.startswith("win"):
        root = os.environ.get("WINDIR") or os.environ.get("SystemRoot") or r"C:\Windows"
        out.append(os.path.join(root, "Fonts"))
        lad = os.environ.get("LOCALAPPDATA")
        if lad:
            out.append(os.path.join(lad, "Microsoft", "Windows", "Fonts"))
    elif sys.platform == "darwin":
        out += ["/System/Library/Fonts", "/Library/Fonts",
                os.path.join(home, "Library", "Fonts")]
    else:
        xdg_home = os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
        out.append(os.path.join(xdg_home, "fonts"))
        out.append(os.path.join(home, ".fonts"))
        for d in (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":"):
            if d:
                out.append(os.path.join(d, "fonts"))
    seen = set()
    uniq = []
    for p in out:
        k = os.path.normcase(os.path.abspath(p))
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq


# =============================================================================
# Worker processes
# =============================================================================
_IDLE_RETIRE_SEC = 600.0       # a pool bigger than needed and idle this long shrinks


class _Workers:
    """One lazily created spawn-based process pool, reused across calls; shrunk
    when it sat idle and is bigger than needed; shut down at interpreter exit."""

    def __init__(self):
        self._lock = threading.Lock()
        self._pool = None
        self._size = 0
        self._last = 0.0

    def _get(self, n):
        now = time.monotonic()
        if (self._pool is not None and self._size > n
                and (now - self._last) > _IDLE_RETIRE_SEC):
            self._pool.shutdown(wait=True)
            self._pool = None
        if self._pool is None or self._size < n:
            if self._pool is not None:
                self._pool.shutdown(wait=True)
            self._pool = _cf.ProcessPoolExecutor(max_workers=n,
                                                 mp_context=_mp.get_context("spawn"))
            self._size = n
        self._last = now
        return self._pool

    def start(self, fn, tasks, n_workers):
        with self._lock:
            pool = self._get(max(1, int(n_workers)))
            futures = [pool.submit(fn, t) for t in tasks]
        return _Batch(futures)

    def shutdown(self):
        with self._lock:
            if self._pool is not None:
                self._pool.shutdown(wait=True)
                self._pool = None
                self._size = 0


class _Batch:
    __slots__ = ("_futures",)

    def __init__(self, futures):
        self._futures = futures

    def results(self):
        try:
            return [f.result() for f in self._futures]
        except BrokenProcessPool as e:
            raise _host.WorkerLost(str(e)) from None


def _logical_cores():
    fn = getattr(os, "process_cpu_count", None)      # 3.13+: affinity / cgroup aware
    n = None
    if fn is not None:
        try:
            n = fn()
        except OSError:
            n = None
    if n is None:
        aff = getattr(os, "sched_getaffinity", None)  # Linux: cores available to us
        if aff is not None:
            try:
                n = len(aff(0))
            except OSError:
                n = None
    if n is None:
        n = os.cpu_count()
    return int(n) if n else None


# =============================================================================
# Native core (ctypes)
# =============================================================================

_C_VP = ctypes.c_void_p
_C_SZ = ctypes.c_size_t
_C_I32 = ctypes.c_int32
_C_I64 = ctypes.c_int64
_C_I64P = ctypes.POINTER(ctypes.c_int64)
_C_SZP = ctypes.POINTER(ctypes.c_size_t)

_BINDINGS = {
    "downscale_box": ([_C_VP, _C_SZ, _C_SZ, _C_SZ, _C_SZ, _C_I32, _C_VP, _C_VP, _C_VP, _C_SZ, _C_SZ, _C_I64P], _C_I32),
    "fill_polygons_aa": ([_C_VP, _C_SZ, _C_SZ, _C_SZ, _C_VP, _C_VP, _C_SZ, _C_VP, _C_I32, _C_VP,
                          ctypes.c_uint32, _C_I32, _C_VP, _C_VP, _C_I64P], _C_I32),
    "resample_bilinear": ([_C_VP, _C_SZ, _C_SZ, _C_SZ, _C_I64, _C_I64, _C_I64, _C_I64, _C_VP, _C_I32, _C_I32,
                           _C_I32, _C_I64, _C_I64, _C_SZ, _C_SZ, _C_VP, _C_I64P], _C_I32),
    "encode_jpeg_gray": ([_C_VP, _C_SZ, _C_SZ, _C_SZ, _C_I32, _C_VP, _C_SZ, _C_SZP, _C_I64P], _C_I32),
    "encode_jpeg_color": ([_C_VP, _C_SZ, _C_SZ, _C_SZ, _C_I32, _C_VP, _C_SZ, _C_SZP, _C_I64P], _C_I32),
    "alpha_blit": ([_C_VP, _C_SZ, _C_SZ, _C_VP, _C_SZ, _C_SZ, _C_I64, _C_I64, _C_SZ, ctypes.c_double, _C_VP, _C_I64P],
                   _C_I32),
}


def _native_arch():
    m = _platform.machine().lower()
    if m in ("amd64", "x86_64", "x64"):
        return "x64"
    if m in ("arm64", "aarch64"):
        return "arm64"
    return None


def _binary_candidates():
    """``microimg-<arch>.<ext>`` in the package's ``native/`` folder, or in
    ``microimg_native/`` next to the package (source tree) or next to the single-
    file build."""
    if sys.maxsize <= 2 ** 32:
        return []
    arch = _native_arch()
    if arch is None:
        return []
    ext = ".dll" if sys.platform == "win32" else (".dylib" if sys.platform == "darwin" else ".so")
    name = "microimg-%s%s" % (arch, ext)
    dirs = [os.path.join(_PKG_DIR, "native"),
            os.path.join(_PKG_DIR, "microimg_native"),
            os.path.join(os.path.dirname(_PKG_DIR), "microimg_native")]
    return [os.path.join(d, name) for d in dirs]


def _c_ro(data):
    """Read-only C view of bytes / bytearray (bytes are copied, bytearray wrapped)."""
    if isinstance(data, bytes):
        return (ctypes.c_char * len(data)).from_buffer_copy(data)
    return (ctypes.c_char * len(data)).from_buffer(memoryview(data).cast("B"))


def _c_rw(buf):
    return (ctypes.c_char * len(buf)).from_buffer(buf)


def _cptr(arr):
    return ctypes.cast(arr, _C_VP) if arr is not None else None


class _NativeCore:
    """The loaded binary behind the door's native_core() contract."""

    def __init__(self, dll, path, abi):
        self._dll = dll
        self._path = path
        self.abi_version = abi
        self._luts = {}
        self._luts_lock = threading.Lock()

    def info(self):
        return {"binary": self._path, "abi": self.abi_version, "arch": _native_arch()}

    def _call(self, name, args, slots):
        buf = (_C_I64 * 6)(*slots)
        code = getattr(self._dll, name)(*args, buf)
        slots[:] = [int(v) for v in buf]
        return code

    def downscale_box(self, src, w, h, bpp, factor, dst, dw, dh, slots):
        s = _c_ro(src)
        d = _c_rw(dst)
        return self._call("downscale_box",
                          (_cptr(s), w, h, bpp, factor, 0, None, None, _cptr(d), dw, dh), slots)

    def _lut_arrays(self, lin, delin):
        key = (id(lin), id(delin))
        with self._luts_lock:
            c = self._luts.get(key)
            if c is None:
                c = ((ctypes.c_uint16 * 256)(*[int(v) for v in lin]),
                     (ctypes.c_ubyte * 65536)(*[int(v) for v in delin]), lin, delin)
                self._luts[key] = c          # keeps lin/delin alive: ids stay unique
            return c

    def fill_polygons_aa(self, buf, w, h, bpp, coords, ring_lens, color, even_odd,
                         clip, samples, lin, delin, slots):
        carr = (ctypes.c_double * len(coords))(*coords) if coords else (ctypes.c_double * 1)()
        larr = (ctypes.c_uint32 * len(ring_lens))(*ring_lens) if ring_lens else (ctypes.c_uint32 * 1)()
        col = (ctypes.c_ubyte * bpp).from_buffer_copy(bytes(color[:bpp]))
        clip_arr = None
        if clip is not None:
            clip_arr = (ctypes.c_int32 * 4)(*[int(v) for v in clip])
        gamma = 0
        lin_arr = delin_arr = None
        if lin is not None and delin is not None:
            gamma = 1
            lin_arr, delin_arr = self._lut_arrays(lin, delin)[:2]
        return self._call("fill_polygons_aa",
                          (_cptr(_c_rw(buf)), w, h, bpp, _cptr(carr), _cptr(larr), len(ring_lens),
                           _cptr(col), 1 if even_odd else 0, _cptr(clip_arr), samples, gamma,
                           _cptr(lin_arr), _cptr(delin_arr)), slots)

    def resample_bilinear(self, src, sw, sh, bpp, sx0, sy0, srw, srh, inv, achan,
                          premult, edge_clamp, ox, oy, ow, oh, dst, slots):
        invarr = (ctypes.c_double * 6)(*[float(v) for v in inv])
        return self._call("resample_bilinear",
                          (_cptr(_c_ro(src)), sw, sh, bpp, sx0, sy0, srw, srh, _cptr(invarr),
                           achan, 1 if premult else 0, 1 if edge_clamp else 0,
                           ox, oy, ow, oh, _cptr(_c_rw(dst))), slots)

    def encode_jpeg(self, color, src, w, h, bpp, quality, dst, slots):
        name = "encode_jpeg_color" if color else "encode_jpeg_gray"
        n = ctypes.c_size_t(0)
        if dst is None:
            code = self._call(name, (_cptr(_c_ro(src)), w, h, bpp, quality, None, 0,
                                     ctypes.byref(n)), slots)
        else:
            code = self._call(name, (_cptr(_c_ro(src)), w, h, bpp, quality, _cptr(_c_rw(dst)),
                                     len(dst), ctypes.byref(n)), slots)
        return code, int(n.value)

    def alpha_blit(self, canvas, cw, ch, sprite, sw, sh, x, y, channels, opacity,
                   mask, slots):
        m = _c_ro(mask) if mask is not None else None
        return self._call("alpha_blit",
                          (_cptr(_c_rw(canvas)), cw, ch, _cptr(_c_ro(sprite)), sw, sh, int(x), int(y),
                           channels, float(opacity), _cptr(m)), slots)


def _load_native():
    """The core for this machine, or (None, reason)."""
    tried = []
    for path in _binary_candidates():
        if not os.path.isfile(path):
            tried.append(path)
            continue
        try:
            dll = ctypes.CDLL(path)
            dll.get_abi_version.argtypes = []
            dll.get_abi_version.restype = ctypes.c_uint32
            abi = int(dll.get_abi_version())
            for name, (argtypes, restype) in _BINDINGS.items():
                fn = getattr(dll, name)
                fn.argtypes = argtypes
                fn.restype = restype
        except (OSError, AttributeError) as e:
            return None, "%s: %s" % (path, e)
        return _NativeCore(dll, path, abi), "ok"
    if not tried:
        return None, "no binary for this platform"
    return None, "no binary for this machine (tried: %s)" % "; ".join(tried)


# =============================================================================
# The door
# =============================================================================
class DefaultHost:
    """host.HostMethods on the standard library."""

    def __init__(self):
        self._workers = _Workers()
        self._native_lock = threading.Lock()
        self._native = None
        self._native_reason = None
        atexit.register(self._workers.shutdown)

    # locks
    def new_lock(self, reentrant=False):
        return threading.RLock() if reentrant else threading.Lock()

    # settings
    def setting(self, name):
        return os.environ.get(name)

    def platform(self):
        if sys.platform.startswith("win"):
            return "win"
        if sys.platform == "darwin":
            return "darwin"
        return "linux"

    # files
    def font_dirs(self):
        return _os_font_dirs()

    def scan_dir(self, path):
        out = []
        with os.scandir(path) as it:
            for e in it:
                try:
                    if e.is_dir(follow_symlinks=False):
                        out.append((e.name, "dir", 0, 0))
                    elif e.is_file(follow_symlinks=True):
                        st = e.stat(follow_symlinks=True)
                        out.append((e.name, "file", st.st_size, st.st_mtime_ns))
                    else:
                        out.append((e.name, "other", 0, 0))
                except OSError:
                    out.append((e.name, "other", 0, 0))
        return out

    def dir_mtime(self, path):
        try:
            st = os.stat(path)
        except OSError:
            return None
        return st.st_mtime_ns if stat.S_ISDIR(st.st_mode) else None

    def open_file(self, path):
        # Judge the OPEN descriptor (fstat), not a stat made before: a file swapped
        # for a FIFO in between would block open() forever. Non-blocking open where
        # the OS has it (POSIX), so even a FIFO opened here returns at once; Windows
        # has no O_NONBLOCK and its set_blocking works on pipes only.
        nonblock = getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | nonblock)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise OSError("not a regular file: %r" % (path,))
            if nonblock:
                os.set_blocking(fd, True)
            f = os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise
        return _FileHandle(f, st.st_size, st.st_mtime_ns)

    def real_path(self, path):
        return os.path.realpath(path)

    def join_path(self, folder, name):
        return os.path.join(folder, name)

    # worker processes
    def cpu_count(self):
        return _logical_cores()

    def start_workers(self, fn, tasks, n_workers):
        return self._workers.start(fn, tasks, n_workers)

    def shutdown_workers(self):
        self._workers.shutdown()

    # native core
    def native_core(self):
        with self._native_lock:
            if self._native_reason is None:
                self._native, self._native_reason = _load_native()
            return self._native

    def native_reason(self):
        self.native_core()
        return self._native_reason


_DEFAULT_HOST = DefaultHost()
DEFAULT_HOST_STATE = (_DEFAULT_HOST, _host._build_locks(_DEFAULT_HOST))
