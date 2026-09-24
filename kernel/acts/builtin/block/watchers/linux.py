# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Наблюдатель Linux — `inotify` через `ctypes` (документация ядра Linux `inotify(7)`, пересказ; вердикт 1.6 п.6).

На каждый файл — своя подписка (`inotify_add_watch`) с маской «изменён / атрибуты / закрыт после записи /
удалён / перемещён». События читает поток слоя из неблокирующего дескриптора через `select` квантами; порядок
чтения — очередь ядра ОС. Переполнение очереди (`IN_Q_OVERFLOW`) → одно событие «пересканировать всё».
Остановка — флаг: поток выходит на ближайшем кванте, дескриптор закрывается после выхода потока.
"""
import ctypes
import os
import select
import struct

from kernel.acts.builtin.block.watchers import RESCAN, FileSystemWatcherBase
from sync.threads import spawn_thread

IN_MODIFY = 0x00000002
IN_ATTRIB = 0x00000004
IN_CLOSE_WRITE = 0x00000008
IN_DELETE_SELF = 0x00000400
IN_MOVE_SELF = 0x00000800
IN_IGNORED = 0x00008000
IN_Q_OVERFLOW = 0x00004000
IN_NONBLOCK = 0o4000
IN_CLOEXEC = 0o2000000
WATCH_MASK = IN_MODIFY | IN_ATTRIB | IN_CLOSE_WRITE | IN_DELETE_SELF | IN_MOVE_SELF
#: Заголовок события: wd (int32), mask (uint32), cookie (uint32), len (uint32); дальше имя длиной len.
_EVENT_HEADER = struct.Struct('iIII')
#: Буфер чтения: 64 КиБ — сотни событий за один `read`, переполнения буфера чтения не бывает.
READ_BUFFER = 64 * 1024
#: Квант ожидания потока чтения: 200 мс — верх коридора канона; остановка видна не позже кванта.
READ_QUANTUM = 0.2


def _libc():
    libc = ctypes.CDLL(None, use_errno=True)
    for name in ('inotify_init1', 'inotify_add_watch', 'inotify_rm_watch'):
        if not hasattr(libc, name):
            raise OSError(f'в libc нет {name}: inotify недоступен')
    libc.inotify_init1.argtypes = (ctypes.c_int,)
    libc.inotify_init1.restype = ctypes.c_int
    libc.inotify_add_watch.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32)
    libc.inotify_add_watch.restype = ctypes.c_int
    libc.inotify_rm_watch.argtypes = (ctypes.c_int, ctypes.c_int)
    libc.inotify_rm_watch.restype = ctypes.c_int
    return libc


class InotifyWatcher(FileSystemWatcherBase):
    kind = 'inotify'

    def __init__(self, paths=()):
        self._libc = _libc()
        self._fd = self._libc.inotify_init1(IN_NONBLOCK | IN_CLOEXEC)
        if self._fd < 0:
            errno = ctypes.get_errno()
            raise OSError(errno, f'inotify_init1: {os.strerror(errno)}')
        self._by_wd = {}
        self._by_path = {}
        self._stopping = False
        self._thread = None
        try:
            super().__init__(paths)
        except BaseException:
            os.close(self._fd)
            raise
        self._thread = spawn_thread(self._reader, sanity=self._wanted, name='block-watch-inotify')

    def _wanted(self):
        return not self._stopping

    def _on_add(self, path):
        wd = self._libc.inotify_add_watch(self._fd, os.fsencode(path), WATCH_MASK)
        if wd < 0:
            errno = ctypes.get_errno()
            raise OSError(errno, f'inotify_add_watch({path}): {os.strerror(errno)}')
        self._by_wd[wd] = path
        self._by_path[path] = wd

    def _on_remove(self, path):
        wd = self._by_path.pop(path, None)
        if wd is not None:
            self._by_wd.pop(wd, None)
            self._libc.inotify_rm_watch(self._fd, wd)

    def _reader(self):
        # Дескриптор закрывает сам поток на выходе: `close()` зовётся и из потока цикла событий, где ждать поток
        # нельзя (железное правило этажей), а закрыть дескриптор под чужим `select` — неопределённое поведение.
        fd = self._fd
        try:
            while not self._stopping:
                try:
                    ready, _, _ = select.select([fd], [], [], READ_QUANTUM)
                except (OSError, ValueError):
                    return
                if not ready:
                    continue
                try:
                    data = os.read(fd, READ_BUFFER)
                except BlockingIOError:
                    continue
                except OSError:
                    return
                self._parse(data)
        finally:
            os.close(fd)

    def _parse(self, data):
        offset = 0
        size = _EVENT_HEADER.size
        while offset + size <= len(data):
            wd, mask, _cookie, length = _EVENT_HEADER.unpack_from(data, offset)
            offset += size + length
            if mask & IN_Q_OVERFLOW:
                self._emit(RESCAN)
                continue
            if mask & IN_IGNORED:
                continue
            path = self._by_wd.get(wd)
            if path is not None:
                self._emit(path)

    def _on_close(self):
        self._stopping = True               # поток выйдет на ближайшем кванте и закроет дескриптор сам
        if self._thread is None:
            os.close(self._fd)
