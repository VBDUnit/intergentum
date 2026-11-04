# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""The world of the gate on the plain standard library -- for a process without the
host system (a worker). The ONLY file of the library that touches the world; the
gate (``__init__``) judges every path before any of these is called."""
import os
import stat as _stat
import sys


def system():
    """The platform name of this process (``sys.platform``)."""
    return sys.platform


def windir():
    """The Windows folder (%WINDIR%, else %SystemRoot%), or None."""
    return os.environ.get("WINDIR") or os.environ.get("SystemRoot")


class OsWorld:
    """The five questions of the gate, asked of the OS directly."""

    def link_kind(self, path):
        try:
            mode = os.lstat(path).st_mode
        except (FileNotFoundError, NotADirectoryError):
            return None
        if _stat.S_ISLNK(mode):
            return "link"
        if _stat.S_ISREG(mode):
            return "file"
        if _stat.S_ISDIR(mode):
            return "dir"
        return "other"

    def read_link(self, path):
        try:
            return os.readlink(path)
        except OSError:
            return None

    def list_names(self, path):
        return os.listdir(path)

    def stat(self, path):
        st = os.stat(path)
        return st.st_size, st.st_mtime_ns

    def names(self, path):
        return os.stat(path).st_nlink

    def dir_mtime(self, path):
        return os.stat(path).st_mtime_ns

    def read(self, path, offset=0, size=None):
        # The OPEN descriptor is judged (fstat), not a stat made before: a file swapped
        # for a FIFO in between would block a read forever. Non-blocking open where the
        # OS has it (POSIX), so even a FIFO opened here returns at once.
        nonblock = getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_BINARY", 0) | nonblock)
        try:
            st = os.fstat(fd)
            if not _stat.S_ISREG(st.st_mode):
                raise PermissionError(13, "not a regular file", path)
            if nonblock:
                os.set_blocking(fd, True)
            with os.fdopen(fd, "rb") as f:
                fd = None
                f.seek(offset)
                return f.read() if size is None else f.read(size)
        finally:
            if fd is not None:
                os.close(fd)
