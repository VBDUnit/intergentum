# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""core.host_default — дверь хоста по умолчанию на стандартной библиотеке (ТЗ_ЛИНТЕР п.1; устройство —
`host_default.py` microimg, код Дмитрия). ЕДИНСТВЕННЫЙ файл пакета, который трогает мир ради двери:
файлы, папки, окружение, платформа, часы. Грузится ЛЕНИВО — при первом `core.host.get_host()` без
вставленной двери, не при `import micro3d`. Контракт — `core.host` (docstring)."""
import os
import stat
import sys
import time


class _FileHandle:
    """Открытый обычный файл: размер и чтение по смещению."""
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
    env = os.environ.get("MICRO3D_FONT_DIRS")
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
        out += ["/System/Library/Fonts", "/Library/Fonts", os.path.join(home, "Library", "Fonts")]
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


class DefaultHost:
    """Контракт двери на стандартной библиотеке."""

    def setting(self, name):
        return os.environ.get(name)

    def platform(self):
        if sys.platform.startswith("win"):
            return "win"
        if sys.platform == "darwin":
            return "darwin"
        return "linux"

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
        # судим ОТКРЫТЫЙ дескриптор (fstat), а не stat до открытия: файл, подменённый FIFO между
        # ними, повесил бы open() навсегда; неблокирующее открытие (POSIX) — FIFO возвращает сразу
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

    def write_file(self, path, data):
        with open(path, "wb") as f:
            f.write(data)

    def monotonic(self):
        """Часы процесса (секунды, монотонно) — для бюджетов времени (`render_progressive(seconds=)`).
        Дверь системы может считать рабочее время без пауз мира."""
        return time.monotonic()


DEFAULT_HOST = DefaultHost()
