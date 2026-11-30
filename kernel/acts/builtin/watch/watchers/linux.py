# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Наблюдатели Linux — `inotify` через `ctypes` (документация ядра Linux `inotify(7)`, пересказ; вердикт 1.6 п.6;
ТЗ `TZ_kernel_fs_watcher` §1.2).

**Один экземпляр inotify на процесс** (`_InotifyHub`). У Linux лимит экземпляров на пользователя мал (по умолчанию
128), а «один путь — один наблюдатель» рождает их сотнями; поэтому все наблюдатели процесса — и приватные `watch.*`,
и публичные `fs.watch.*` — подписываются у одного хаба: один дескриптор, один поток-читатель, раздача событий по номеру
подписки (`wd`) получателям. Один путь у двух наблюдателей — один `wd` (inotify отдаёт тот же номер тому же inode),
маски складываются (`IN_MASK_ADD`). Хаб живёт, пока есть подписки: последняя снята — поток выходит на ближайшем
кванте и сам закрывает дескриптор; следующая подписка рождает новый хаб.

`InotifyWatcher` — приватный наблюдатель файлов (`watch.*`): событие по файлу → его путь. `InotifyTreeWatcher` —
публичный (`fs.watch.*`): папка (рекурсивно — со всеми подпапками, новые подхватываются по «создана папка») либо файл —
через его папку с отбором по имени (переживает замену файла переименованием и появление после удаления); события
с видом: создан / изменён / удалён / переименован (пара `IN_MOVED_FROM`/`IN_MOVED_TO` по `cookie` в одном чтении),
переполнение очереди → `rescan`.

Многопоточность: карты хаба — под его `Lock`, и замок этот держится микросекунды по построению: под ним — только
словарь подписок и один системный вызов (`inotify_add_watch` / `inotify_rm_watch`); разбор прочитанных байтов — до
замка, раздача получателям — после, вне замка (получатель вправе подписать новую подпапку, не попадая в замок хаба
повторно). Подписку ставят и снимают и из потока цикла событий (такт наблюдателя настроек, закрытие наблюдателей при
выгрузке): короткий замок цикл законно дожидается — как замки коллекций слоя (`floor_check=False`, арх 006 §3), — а
не падает «нарушением этажа», когда читатель как раз разбирает своё. Слот хаба процесса — без замка: хаб создаётся вне
слота и ставится сравнением-и-обменом; проигравший создатель гасит свой лишний хаб. Получатели только кладут события в
`ConcurrentQueue` своего наблюдателя.
"""
import ctypes
import os
import select
import struct

from kernel.acts.builtin.watch.watchers import RESCAN, FileSystemWatcherBase, TreeWatcherBase
from kernel.acts.results import WATCH_CREATED, WATCH_DELETED, WATCH_MODIFIED, WATCH_RENAMED, WATCH_RESCAN, WatchEvent
from sync.atomic import Atomic
from sync.base import LEVEL_DEFAULT, holders_alive_sanity
from sync.locks import Lock
from sync.threads import spawn_thread

IN_MODIFY = 0x00000002
IN_ATTRIB = 0x00000004
IN_CLOSE_WRITE = 0x00000008
IN_MOVED_FROM = 0x00000040
IN_MOVED_TO = 0x00000080
IN_CREATE = 0x00000100
IN_DELETE = 0x00000200
IN_DELETE_SELF = 0x00000400
IN_MOVE_SELF = 0x00000800
IN_Q_OVERFLOW = 0x00004000
IN_IGNORED = 0x00008000
IN_ONLYDIR = 0x01000000
IN_DONT_FOLLOW = 0x02000000
IN_MASK_ADD = 0x20000000
IN_ISDIR = 0x40000000
IN_NONBLOCK = 0o4000
IN_CLOEXEC = 0o2000000
#: Маска приватного наблюдателя файла: изменён / атрибуты / закрыт после записи / удалён / перемещён.
WATCH_MASK = IN_MODIFY | IN_ATTRIB | IN_CLOSE_WRITE | IN_DELETE_SELF | IN_MOVE_SELF
#: Маска папки публичного наблюдателя: всё, что меняет её содержимое, и судьба самой папки.
DIR_MASK = (IN_MODIFY | IN_ATTRIB | IN_MOVED_FROM | IN_MOVED_TO | IN_CREATE | IN_DELETE
            | IN_DELETE_SELF | IN_MOVE_SELF | IN_ONLYDIR | IN_DONT_FOLLOW)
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


class _HubStopping(Exception):
    """Хаб уже гасится (последняя подписка снята) — подписку ставить в новый."""


class _InotifyHub:
    """Один экземпляр inotify процесса: `add(path, mask, sink) → (wd, номер)`, `remove(подписка)`.

    `sink(wd, mask, cookie, name)` зовётся в потоке хаба вне его замка; `wd = -1` — переполнение очереди (всем)."""

    def __init__(self):
        self._libc = _libc()
        self._fd = self._libc.inotify_init1(IN_NONBLOCK | IN_CLOEXEC)
        if self._fd < 0:
            errno = ctypes.get_errno()
            raise OSError(errno, f'inotify_init1: {os.strerror(errno)}')
        # Короткий по построению (см. шапку): поток цикла берёт его законно, как замки коллекций слоя.
        self._lock = Lock('watcher:inotify-hub', level=LEVEL_DEFAULT, floor_check=False)
        self._sinks = {}                 # wd → {номер: получатель}
        self._serial = 0
        self._stopping = False
        self._thread = spawn_thread(self._reader, sanity=self._wanted, name='watch-inotify-hub')

    def _wanted(self):
        return not self._stopping

    @property
    def stopping(self):
        return self._stopping

    def add(self, path, mask, sink):
        with self._lock.held(holders_alive_sanity(self._lock)):
            if self._stopping:
                raise _HubStopping()
            wd = self._libc.inotify_add_watch(self._fd, os.fsencode(path), mask | IN_MASK_ADD)
            if wd < 0:
                errno = ctypes.get_errno()
                raise OSError(errno, f'inotify_add_watch({path}): {os.strerror(errno)}')
            self._serial += 1
            self._sinks.setdefault(wd, {})[self._serial] = sink
            return wd, self._serial

    def remove(self, subscription):
        """Снять подписку; последняя у `wd` — снять наблюдение ОС; последняя у хаба — погасить хаб."""
        wd, number = subscription
        with self._lock.held(holders_alive_sanity(self._lock)):
            sinks = self._sinks.get(wd)
            if sinks is None or sinks.pop(number, None) is None:
                return
            if not sinks:
                del self._sinks[wd]
                self._libc.inotify_rm_watch(self._fd, wd)
            if not self._sinks:
                self._stopping = True      # поток выйдет на ближайшем кванте и закроет дескриптор сам

    def _reader(self):
        # Дескриптор закрывает сам поток на выходе: `remove()` зовётся и из потока цикла событий, где ждать поток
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
                for sink, args in self._route(data):
                    sink(*args)
        finally:
            os.close(fd)

    def stop_unused(self):
        """Погасить хаб, у которого нет и не будет подписок (проиграл гонку за слот процесса)."""
        with self._lock.held(holders_alive_sanity(self._lock)):
            if not self._sinks:
                self._stopping = True

    def _route(self, data):
        """Разбор чтения → список (получатель, аргументы) для раздачи вне замка: байты — до замка, под замком — только
        поиск получателей в словаре."""
        events = []
        offset = 0
        size = _EVENT_HEADER.size
        while offset + size <= len(data):
            wd, mask, cookie, length = _EVENT_HEADER.unpack_from(data, offset)
            raw = data[offset + size:offset + size + length]
            offset += size + length
            events.append((wd, mask, cookie, os.fsdecode(raw.split(b'\0', 1)[0]) if length else ''))
        out = []
        with self._lock.held(holders_alive_sanity(self._lock)):
            for wd, mask, cookie, name in events:
                if mask & IN_Q_OVERFLOW:
                    for sinks in self._sinks.values():
                        out.extend((sink, (-1, mask, cookie, '')) for sink in sinks.values())
                    continue
                sinks = self._sinks.get(wd)
                if not sinks:
                    continue
                out.extend((sink, (wd, mask, cookie, name)) for sink in sinks.values())
                if mask & IN_IGNORED:
                    del self._sinks[wd]           # ОС сама сняла наблюдение (inode удалён) — номер больше не живёт
                    if not self._sinks:
                        self._stopping = True
        return out


#: Хаб процесса (хаб гаснет без подписок, следующая подписка рождает новый); замена — сравнением-и-обменом.
_HUB = Atomic(None)


def _live_hub():
    """Живой хаб процесса: нет или гаснет — создать вне слота и поставить; проиграл гонку — свой погасить."""
    while True:
        hub = _HUB.get()
        if hub is not None and not hub.stopping:
            return hub
        fresh = _InotifyHub()
        if _HUB.compare_exchange(hub, fresh) is hub:
            return fresh
        fresh.stop_unused()


def _subscribe(path, mask, sink):
    """Подписка у живого хаба процесса (гаснущий — заменить новым)."""
    while True:
        hub = _live_hub()
        try:
            return hub, hub.add(path, mask, sink)
        except _HubStopping:
            continue


def hub_count():
    """Сколько живых экземпляров inotify держит процесс через хаб (0 или 1) — для тестов и диагностики."""
    hub = _HUB.get()
    return 0 if hub is None or hub.stopping else 1


class InotifyWatcher(FileSystemWatcherBase):
    """Приватный наблюдатель файлов (`watch.*`): событие по файлу → его путь."""

    kind = 'inotify'

    def __init__(self, paths=()):
        self._by_wd = {}
        self._by_path = {}                # путь → (хаб, подписка)
        _libc()                           # нет inotify — отказ сразу, `create()` уйдёт в опрос
        super().__init__(paths)

    def _on_add(self, path):
        hub, subscription = _subscribe(path, WATCH_MASK, self._sink)
        self._by_wd[subscription[0]] = path
        self._by_path[path] = (hub, subscription)

    def _on_remove(self, path):
        found = self._by_path.pop(path, None)
        if found is not None:
            hub, subscription = found
            self._by_wd.pop(subscription[0], None)
            hub.remove(subscription)

    def _sink(self, wd, mask, _cookie, _name):
        if wd < 0:
            self._emit(RESCAN)
            return
        if mask & IN_IGNORED:
            return
        path = self._by_wd.get(wd)
        if path is not None:
            self._emit(path)

    def _on_close(self):
        with self._lock.held(holders_alive_sanity(self._lock)):
            subscriptions = tuple(self._by_path.values())
            self._by_path.clear()
            self._by_wd.clear()
        for hub, subscription in subscriptions:
            hub.remove(subscription)


class InotifyTreeWatcher(TreeWatcherBase):
    """Публичный наблюдатель одного пути (`fs.watch.*`): папка (рекурсивно или нет) либо файл через его папку."""

    kind = 'inotify'

    def __init__(self, root, recursive):
        super().__init__(root, recursive)
        self._lock = Lock('watcher:inotify-tree', level=LEVEL_DEFAULT)
        self._dirs = {}                   # wd → папка (абсолютный путь)
        self._subscriptions = {}          # папка → (хаб, подписка)
        self._moves = {}                  # cookie → (путь, папка ли) — «откуда», ждущее пары
        if os.path.isdir(root):
            self._target = None           # наблюдаем саму папку
            self._watch_tree(root, report=False)
        else:
            parent = os.path.dirname(root) or '.'
            if not os.path.isdir(parent):
                raise FileNotFoundError(f'папки наблюдаемого файла нет: {parent}')
            self._target = os.path.basename(root)
            self._watch_dir(parent)

    # --- подписки ---

    def _watch_dir(self, directory):
        hub, subscription = _subscribe(directory, DIR_MASK, self._sink)
        with self._lock.held(holders_alive_sanity(self._lock)):
            if self._closed:
                closed = True
            else:
                closed = False
                self._dirs[subscription[0]] = directory
                self._subscriptions[directory] = (hub, subscription)
        if closed:
            hub.remove(subscription)

    def _watch_tree(self, directory, report):
        """Папка и (рекурсивно) подпапки; `report` — новые элементы, найденные внутри, отдать как «создан» (папка
        появилась целиком: то, что успело лечь в неё до подписки, иначе не увидеть)."""
        pending = [directory]
        while pending:
            current = pending.pop()
            try:
                self._watch_dir(current)
            except FileNotFoundError:
                continue                       # исчезла по дороге — её событие удаления придёт от родителя
            if not self._recursive and current != self._root:
                continue
            try:
                with os.scandir(current) as found:
                    entries = list(found)
            except OSError:
                continue
            for entry in entries:
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                if report:
                    self._emit(WatchEvent(entry.path, WATCH_CREATED, is_dir))
                if is_dir and self._recursive:
                    pending.append(entry.path)

    def _forget_dir(self, directory, prefix=False):
        with self._lock.held(holders_alive_sanity(self._lock)):
            gone = [d for d in self._subscriptions
                    if d == directory or (prefix and d.startswith(directory + os.sep))]
            removed = [self._subscriptions.pop(d) for d in gone]
            for d in gone:
                for wd, known in tuple(self._dirs.items()):
                    if known == d:
                        del self._dirs[wd]
        for hub, subscription in removed:
            hub.remove(subscription)

    def _rename_dirs(self, old, new):
        """Папка переехала внутри наблюдаемого дерева: подписки ОС едут за inode, наши пути — переписать."""
        with self._lock.held(holders_alive_sanity(self._lock)):
            for wd, known in tuple(self._dirs.items()):
                if known == old or known.startswith(old + os.sep):
                    moved = new + known[len(old):]
                    self._dirs[wd] = moved
                    self._subscriptions[moved] = self._subscriptions.pop(known)

    # --- события ---

    def _sink(self, wd, mask, cookie, name):
        if wd < 0:
            self._emit(WatchEvent(self._root, WATCH_RESCAN, None))
            return
        with self._lock.held(holders_alive_sanity(self._lock)):
            directory = self._dirs.get(wd)
            if mask & IN_IGNORED:
                self._dirs.pop(wd, None)
                if directory is not None:
                    self._subscriptions.pop(directory, None)
        if directory is None or mask & IN_IGNORED:
            return
        if mask & (IN_DELETE_SELF | IN_MOVE_SELF):
            if self._target is None and directory == self._root:
                self._emit(WatchEvent(self._root, WATCH_DELETED, True))
            return                             # подпапку — родитель уже сообщил удалением или переездом
        if not name:
            return
        if self._target is not None and name != self._target:
            return
        path = os.path.join(directory, name)
        is_dir = bool(mask & IN_ISDIR)
        if mask & IN_CREATE:
            self._emit(WatchEvent(path, WATCH_CREATED, is_dir))
            if is_dir and self._recursive and self._target is None:
                self._watch_tree(path, report=True)
        elif mask & IN_DELETE:
            self._emit(WatchEvent(path, WATCH_DELETED, is_dir))
        elif mask & IN_MOVED_FROM:
            with self._lock.held(holders_alive_sanity(self._lock)):
                self._moves[cookie] = [path, is_dir, 0]
        elif mask & IN_MOVED_TO:
            with self._lock.held(holders_alive_sanity(self._lock)):
                moved = self._moves.pop(cookie, None)
            if moved is None:
                self._emit(WatchEvent(path, WATCH_CREATED, is_dir))
                if is_dir and self._recursive and self._target is None:
                    self._watch_tree(path, report=True)
            else:
                self._emit(WatchEvent(path, WATCH_RENAMED, is_dir, moved[0]))
                if is_dir and self._recursive:
                    self._rename_dirs(moved[0], path)
        elif not is_dir and mask & (IN_MODIFY | IN_ATTRIB):
            # Закрытие пишущего дескриптора без записи не меняет файл. Один wd может обслуживать разные подписки.
            self._emit(WatchEvent(path, WATCH_MODIFIED, False))

    def _flush_moves(self):
        """«Откуда» без пары — уехало за пределы наблюдения: для нас удалено. Пара «откуда/куда» может лечь в разные
        чтения хаба, поэтому непарное ждёт один лишний вызов `drain` и только потом считается удалённым."""
        with self._lock.held(holders_alive_sanity(self._lock)):
            stale = [cookie for cookie, move in self._moves.items() if move[2] >= 1]
            for move in self._moves.values():
                move[2] += 1
            gone = [self._moves.pop(cookie) for cookie in stale]
        for path, is_dir, _age in gone:
            self._emit(WatchEvent(path, WATCH_DELETED, is_dir))
            if is_dir:
                self._forget_dir(path, prefix=True)

    def drain(self):
        self._flush_moves()
        return super().drain()

    def _on_close(self):
        with self._lock.held(holders_alive_sanity(self._lock)):
            subscriptions = tuple(self._subscriptions.values())
            self._subscriptions.clear()
            self._dirs.clear()
        for hub, subscription in subscriptions:
            hub.remove(subscription)
