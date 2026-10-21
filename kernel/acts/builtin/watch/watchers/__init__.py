# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Наблюдатели изменений файлов для тел актов `block.watch.*` (концепт 010 «Меры защиты»; вердикт 1.6 п.6).

`FileSystemWatcherBase` — интерфейс: `add(path)`, `remove(path)`, `drain() → кортеж путей` (накопленные события
без ожидания; `('*',)` — «пересканировать всё»: очередь ОС переполнилась), `close()`. Реализации по ОС —
Linux (`inotify` через ctypes), macOS/BSD (`kqueue`), Windows (`ReadDirectoryChangesW` через ctypes); где ни одна
не работает — опрос отпечатков (`PollingWatcher`). `create(paths)` выбирает реализацию сама и при отказе нативной
откатывается на опрос. Живут внутри тел актов: внешний мир, сюда ядру дороги нет.

Многопоточность: нативные наблюдатели читают события в потоке слоя (`spawn_thread`), складывают пути в
`ConcurrentQueue` слоя, `drain` забирает их в потоке вызывающего её же `drain()`. Набор путей — под `Lock` слоя.
"""
import os
import sys

from sync.base import LEVEL_DEFAULT, holders_alive_sanity
from sync.collections_concurrent import ConcurrentQueue
from sync.locks import Lock

RESCAN = '*'


class FileSystemWatcherBase:
    """Общее: набор наблюдаемых путей под замком, очередь событий, `drain`."""

    kind = 'base'

    def __init__(self, paths=()):
        self._lock = Lock(f'watcher:{self.kind}', level=LEVEL_DEFAULT)
        self._paths = set()
        self._events = ConcurrentQueue(f'watcher:{self.kind}:events')
        self._closed = False
        for path in paths:
            self.add(path)

    def add(self, path):
        with self._lock.held(holders_alive_sanity(self._lock)):
            if path in self._paths:
                return False
            self._paths.add(path)
            self._on_add(path)
            return True

    def remove(self, path):
        with self._lock.held(holders_alive_sanity(self._lock)):
            if path not in self._paths:
                return False
            self._paths.discard(path)
            self._on_remove(path)
            return True

    def paths(self):
        with self._lock.held(holders_alive_sanity(self._lock)):
            return tuple(self._paths)

    def drain(self):
        """Забрать накопленные события (без ожидания); повторы схлопываются, `RESCAN` — один и первым."""
        events = list(self._events.drain())
        events.extend(self._poll())
        if not events:
            return ()
        if RESCAN in events:
            return (RESCAN,)
        seen = []
        for path in events:
            if path not in seen:
                seen.append(path)
        return tuple(seen)

    def close(self):
        if self._closed:
            return
        self._closed = True
        self._on_close()

    def _emit(self, path):
        self._events.enqueue(path)

    # --- контракт реализации ---

    def _on_add(self, path):
        """Подписать путь у ОС (под замком набора)."""

    def _on_remove(self, path):
        """Отписать путь у ОС (под замком набора)."""

    def _poll(self):
        """Дополнительные события при `drain` (опрос); нативные — пусто."""
        return ()

    def _on_close(self):
        """Освободить ресурсы ОС."""

    def debug_snapshot(self):
        return {'kind': self.kind, 'paths': len(self._paths), 'queued': self._events.size(), 'closed': self._closed}


class PollingWatcher(FileSystemWatcherBase):
    """Запасная реализация: при каждом `drain` сравнивает отпечатки (размер, mtime_ns) со снятыми при `add`."""

    kind = 'polling'

    def __init__(self, paths=()):
        self._stamps = {}
        super().__init__(paths)

    @staticmethod
    def _stamp(path):
        try:
            st = os.stat(path)
        except OSError:
            return None
        return (st.st_size, st.st_mtime_ns)

    def _on_add(self, path):
        self._stamps[path] = self._stamp(path)

    def _on_remove(self, path):
        self._stamps.pop(path, None)

    def _poll(self):
        changed = []
        with self._lock.held(holders_alive_sanity(self._lock)):
            for path, previous in tuple(self._stamps.items()):
                current = self._stamp(path)
                if current != previous:
                    self._stamps[path] = current
                    changed.append(path)
        return changed


def _native_class():
    if sys.platform.startswith('linux'):
        from kernel.acts.builtin.block.watchers.linux import InotifyWatcher
        return InotifyWatcher
    if sys.platform == 'darwin' or 'bsd' in sys.platform:
        from kernel.acts.builtin.block.watchers.bsd import KqueueWatcher
        return KqueueWatcher
    if sys.platform == 'win32':
        from kernel.acts.builtin.block.watchers.windows import DirectoryChangesWatcher
        return DirectoryChangesWatcher
    return None


def create(paths=(), *, prefer_native=True):
    """Наблюдатель для этой ОС; нативная реализация не поднялась — опрос отпечатков."""
    if prefer_native:
        try:
            cls = _native_class()
        except ImportError:
            cls = None
        if cls is not None:
            try:
                return cls(paths)
            except (OSError, AttributeError):    # нет libc-функции, нет прав, нет kqueue — опрос
                pass
    return PollingWatcher(paths)
