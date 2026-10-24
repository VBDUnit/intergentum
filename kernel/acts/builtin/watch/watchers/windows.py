# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Наблюдатель Windows — `ReadDirectoryChangesW` через `ctypes` (документация Microsoft, пересказ; вердикт 1.6 п.6).

Windows наблюдает за КАТАЛОГАМИ: на каждый каталог с наблюдаемыми файлами — свой дескриптор и свой поток слоя,
блокирующийся в `ReadDirectoryChangesW` (фильтр: имя файла, размер, время записи, атрибуты). Событие с именем,
которое есть в наборе наблюдаемых путей каталога, → путь; ноль байт в ответе означает переполнение буфера ОС →
«пересканировать всё». Остановка — `CancelIoEx` и закрытие дескриптора: блокирующий вызов возвращается с ошибкой,
поток выходит.

`DirectoryTreeWatcher` — публичный наблюдатель одного пути (`fs.watch.*`, ТЗ `TZ_kernel_fs_watcher` §1.2): папка — её
дескриптор с поддеревом по флагу `recursive` (Windows рекурсию даёт сам); файл — дескриптор его папки с отбором по имени.
Действия ОС → виды: добавлен — создан, удалён — удалён, изменён — изменён, пара «старое имя / новое имя» —
переименован. Папка ли — ОС не сообщает (`None`). Проверено только разбором на Linux: на настоящей Windows не гонялось.
"""
import ctypes
import ctypes.wintypes as wintypes
import os

from kernel.acts.builtin.watch.watchers import RESCAN, FileSystemWatcherBase, TreeWatcherBase
from kernel.acts.results import WATCH_CREATED, WATCH_DELETED, WATCH_MODIFIED, WATCH_RENAMED, WATCH_RESCAN, WatchEvent
from sync.base import LEVEL_DEFAULT, holders_alive_sanity
from sync.locks import Lock
from sync.threads import spawn_thread

FILE_LIST_DIRECTORY = 0x0001
FILE_SHARE_ALL = 0x0001 | 0x0002 | 0x0004
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_NOTIFY_CHANGE_FILE_NAME = 0x00000001
FILE_NOTIFY_CHANGE_DIR_NAME = 0x00000002
FILE_NOTIFY_CHANGE_ATTRIBUTES = 0x00000004
FILE_NOTIFY_CHANGE_SIZE = 0x00000008
FILE_NOTIFY_CHANGE_LAST_WRITE = 0x00000010
NOTIFY_FILTER = (FILE_NOTIFY_CHANGE_FILE_NAME | FILE_NOTIFY_CHANGE_ATTRIBUTES | FILE_NOTIFY_CHANGE_SIZE
                 | FILE_NOTIFY_CHANGE_LAST_WRITE)
#: Буфер событий каталога: 64 КиБ — сотни записей; переполнение (ноль байт в ответе) → пересканировать всё.
BUFFER_SIZE = 64 * 1024
_INVALID_HANDLE = ctypes.c_void_p(-1).value
#: Фильтр публичного наблюдателя: ещё и имена папок (создание, удаление, переименование подпапок).
TREE_NOTIFY_FILTER = NOTIFY_FILTER | FILE_NOTIFY_CHANGE_DIR_NAME
FILE_ACTION_ADDED = 1
FILE_ACTION_REMOVED = 2
FILE_ACTION_MODIFIED = 3
FILE_ACTION_RENAMED_OLD_NAME = 4
FILE_ACTION_RENAMED_NEW_NAME = 5


def _records(data):
    """Записи `FILE_NOTIFY_INFORMATION` ответа → (действие, относительное имя)."""
    offset = 0
    while True:
        next_offset, action, name_length = (int.from_bytes(data[offset:offset + 4], 'little'),
                                            int.from_bytes(data[offset + 4:offset + 8], 'little'),
                                            int.from_bytes(data[offset + 8:offset + 12], 'little'))
        yield action, data[offset + 12:offset + 12 + name_length].decode('utf-16-le', errors='replace')
        if next_offset == 0:
            return
        offset += next_offset


class _DirectoryWatch:
    """Один наблюдаемый каталог: дескриптор, поток, набор имён файлов (normcase)."""

    __slots__ = ('directory', 'handle', 'names', 'thread', 'stopping')

    def __init__(self, directory):
        self.directory = directory
        self.names = set()
        self.thread = None
        self.stopping = False
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateFileW.restype = ctypes.c_void_p
        self.handle = kernel32.CreateFileW(ctypes.c_wchar_p(directory), FILE_LIST_DIRECTORY, FILE_SHARE_ALL, None,
                                           OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, None)
        if self.handle == _INVALID_HANDLE or self.handle is None:
            raise OSError(ctypes.get_last_error(), f'не удалось открыть каталог для наблюдения: {directory}')


class DirectoryChangesWatcher(FileSystemWatcherBase):
    kind = 'directory_changes'

    def __init__(self, paths=()):
        self._dirs = {}
        self._dirs_lock = Lock('watcher:dirs', level=LEVEL_DEFAULT)
        super().__init__(paths)

    def _on_add(self, path):
        directory = os.path.dirname(path)
        name = os.path.normcase(os.path.basename(path))
        with self._dirs_lock.held(holders_alive_sanity(self._dirs_lock)):
            watch = self._dirs.get(directory)
            if watch is None:
                watch = _DirectoryWatch(directory)
                self._dirs[directory] = watch
                watch.thread = spawn_thread(self._reader, sanity=lambda: not watch.stopping,
                                            name=f'watch-dir:{directory}', args=(watch,))
            watch.names.add(name)

    def _on_remove(self, path):
        directory = os.path.dirname(path)
        name = os.path.normcase(os.path.basename(path))
        with self._dirs_lock.held(holders_alive_sanity(self._dirs_lock)):
            watch = self._dirs.get(directory)
            if watch is None:
                return
            watch.names.discard(name)
            if not watch.names:
                del self._dirs[directory]
                self._stop_watch(watch)

    @staticmethod
    def _stop_watch(watch):
        # Поток не ждём (`close()` зовётся и из потока цикла событий): отменяем ввод-вывод и закрываем дескриптор —
        # блокирующий `ReadDirectoryChangesW` возвращается с ошибкой, поток выходит сам.
        watch.stopping = True
        kernel32 = ctypes.windll.kernel32
        kernel32.CancelIoEx(ctypes.c_void_p(watch.handle), None)
        kernel32.CloseHandle(ctypes.c_void_p(watch.handle))

    def _reader(self, watch):
        kernel32 = ctypes.windll.kernel32
        buffer = ctypes.create_string_buffer(BUFFER_SIZE)
        returned = wintypes.DWORD(0)
        while not watch.stopping:
            ok = kernel32.ReadDirectoryChangesW(ctypes.c_void_p(watch.handle), buffer, BUFFER_SIZE, False,
                                                NOTIFY_FILTER, ctypes.byref(returned), None, None)
            if not ok:
                return                          # дескриптор закрыт при остановке — поток выходит
            if returned.value == 0:
                self._emit(RESCAN)              # буфер ОС переполнился: события потеряны
                continue
            self._parse(watch, buffer.raw[:returned.value])

    def _parse(self, watch, data):
        for _action, name in _records(data):
            if os.path.normcase(name) in watch.names:
                self._emit(os.path.join(watch.directory, name))

    def _on_close(self):
        with self._dirs_lock.held(holders_alive_sanity(self._dirs_lock)):
            watches = tuple(self._dirs.values())
            self._dirs.clear()
        for watch in watches:
            self._stop_watch(watch)


class DirectoryTreeWatcher(TreeWatcherBase):
    """Публичный наблюдатель одного пути: папка (с поддеревом по `recursive`) либо файл через его папку."""

    kind = 'directory_changes'

    def __init__(self, root, recursive):
        super().__init__(root, recursive)
        if os.path.isdir(root):
            directory, self._target, subtree = root, None, recursive
        else:
            directory = os.path.dirname(root)
            if not os.path.isdir(directory):
                raise FileNotFoundError(f'папки наблюдаемого файла нет: {directory}')
            self._target, subtree = os.path.normcase(os.path.basename(root)), False
        self._watch = _DirectoryWatch(directory)
        self._subtree = subtree
        self._old_name = None
        self._watch.thread = spawn_thread(self._reader, sanity=lambda: not self._watch.stopping,
                                          name=f'watch-tree:{directory}')

    def _reader(self):
        kernel32 = ctypes.windll.kernel32
        watch = self._watch
        buffer = ctypes.create_string_buffer(BUFFER_SIZE)
        returned = wintypes.DWORD(0)
        while not watch.stopping:
            ok = kernel32.ReadDirectoryChangesW(ctypes.c_void_p(watch.handle), buffer, BUFFER_SIZE, self._subtree,
                                                TREE_NOTIFY_FILTER, ctypes.byref(returned), None, None)
            if not ok:
                return                          # дескриптор закрыт при остановке — поток выходит
            if returned.value == 0:
                self._emit(WatchEvent(self._root, WATCH_RESCAN, None))
                continue
            for action, name in _records(buffer.raw[:returned.value]):
                self._on_record(action, name)

    def _matches(self, name):
        return self._target is None or os.path.normcase(name) == self._target

    def _on_record(self, action, name):
        path = os.path.join(self._watch.directory, name)
        if action == FILE_ACTION_RENAMED_OLD_NAME:
            self._old_name = (path, self._matches(name))
            return
        if action == FILE_ACTION_RENAMED_NEW_NAME:
            old, self._old_name = self._old_name, None
            new_matches = self._matches(name)
            if old is not None and old[1] and new_matches:
                self._emit(WatchEvent(path, WATCH_RENAMED, None, old[0]))
            elif old is not None and old[1]:
                self._emit(WatchEvent(old[0], WATCH_DELETED, None))      # наблюдаемый файл уехал под другим именем
            elif new_matches:
                self._emit(WatchEvent(path, WATCH_CREATED, None))        # под наблюдаемым именем лёг другой файл
            return
        if not self._matches(name):
            return
        if action == FILE_ACTION_ADDED:
            self._emit(WatchEvent(path, WATCH_CREATED, None))
        elif action == FILE_ACTION_REMOVED:
            self._emit(WatchEvent(path, WATCH_DELETED, None))
        elif action == FILE_ACTION_MODIFIED:
            self._emit(WatchEvent(path, WATCH_MODIFIED, None))

    def _on_close(self):
        DirectoryChangesWatcher._stop_watch(self._watch)
