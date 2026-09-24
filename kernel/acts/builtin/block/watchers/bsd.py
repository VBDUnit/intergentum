# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Наблюдатель macOS/BSD — `kqueue` (`select.kqueue`, фильтр VNODE; документация Python `select`; вердикт 1.6 п.6).

На каждый файл — открытый дескриптор (только чтение) и событие VNODE с флагами «записан / расширен / атрибуты /
удалён / переименован», режим `EV_CLEAR` (событие сбрасывается после чтения). Поток слоя читает события квантами;
остановка — флаг, дескрипторы закрываются после выхода потока.
"""
import os
import select

from kernel.acts.builtin.block.watchers import FileSystemWatcherBase
from sync.threads import spawn_thread

VNODE_FLAGS = (select.KQ_NOTE_WRITE | select.KQ_NOTE_EXTEND | select.KQ_NOTE_ATTRIB | select.KQ_NOTE_DELETE
               | select.KQ_NOTE_RENAME)
#: Событий за одно чтение: 64 — больше, чем файлов меняется за квант при любой честной нагрузке.
MAX_EVENTS = 64
READ_QUANTUM = 0.2


class KqueueWatcher(FileSystemWatcherBase):
    kind = 'kqueue'

    def __init__(self, paths=()):
        self._kq = select.kqueue()
        self._by_fd = {}
        self._by_path = {}
        self._stopping = False
        self._thread = None
        try:
            super().__init__(paths)
        except BaseException:
            self._kq.close()
            raise
        self._thread = spawn_thread(self._reader, sanity=self._wanted, name='block-watch-kqueue')

    def _wanted(self):
        return not self._stopping

    def _on_add(self, path):
        fd = os.open(path, os.O_RDONLY)
        event = select.kevent(fd, filter=select.KQ_FILTER_VNODE, flags=select.KQ_EV_ADD | select.KQ_EV_CLEAR,
                              fflags=VNODE_FLAGS)
        try:
            self._kq.control([event], 0, 0)
        except OSError:
            os.close(fd)
            raise
        self._by_fd[fd] = path
        self._by_path[path] = fd

    def _on_remove(self, path):
        fd = self._by_path.pop(path, None)
        if fd is None:
            return
        self._by_fd.pop(fd, None)
        event = select.kevent(fd, filter=select.KQ_FILTER_VNODE, flags=select.KQ_EV_DELETE)
        try:
            self._kq.control([event], 0, 0)
        except OSError:
            pass                                # дескриптор закрывается ниже — подписка исчезает вместе с ним
        os.close(fd)

    def _reader(self):
        # Дескрипторы закрывает сам поток на выходе: `close()` зовётся и из потока цикла событий, где ждать
        # поток нельзя (железное правило этажей).
        try:
            while not self._stopping:
                try:
                    events = self._kq.control(None, MAX_EVENTS, READ_QUANTUM)
                except (OSError, ValueError):
                    return
                for event in events:
                    path = self._by_fd.get(event.ident)
                    if path is not None:
                        self._emit(path)
        finally:
            self._release()

    def _release(self):
        for fd in tuple(self._by_fd):
            os.close(fd)
        self._by_fd.clear()
        self._by_path.clear()
        self._kq.close()

    def _on_close(self):
        self._stopping = True               # поток выйдет на ближайшем кванте и закроет дескрипторы сам
        if self._thread is None:
            self._release()
