# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Наблюдатель файловой системы ядра — объект, который ядро выдаёт модулю (ТЗ `TZ_kernel_fs_watcher` §1.4–§1.5;
решения владельца 24.10).

**Поверхность.** `watcher.on_change += handler` / `-= handler` (обработчик — только `async def`, принимает
`FileChange`), `close()` и `with`, свойства `path`, `recursive`, `mode`, `owner`, `closed`. Подписывать, отписывать и
закрывать может только модуль-создатель (`FileWatchOwnerError` чужому): обработчик ядро вызывает в кадре владельца, и
чужой обработчик действовал бы от его имени.

**Режимы.** `starting` — до первого такта (функция создания атомарна, акты в ней не зовутся); `native` — события ОС
через `fs.watch.*` (или затеняющий модуль); `polling` — `fs.watch.begin` отказал (нет механизма, путь пока не
существует, лимиты ОС): раз в период обход `fs.tree.*` и сравнение отпечатков (`kernel/lib/file_stamps.py`).
Акты зовутся в кадре владельца: затенение, гейты и карантин — его.

**Что сообщать — сравнением состояния, не временем** (§1.5). Сигнал ОС или такт опроса значит «пойди посмотри»:
отпечаток пути сравнивается с последним известным; совпал — эхо (изменение уже известно), не совпал — `external`.
Изменение, сделанное актом ядра, приходит запиской от обёртки файловых актов (`KernelFileWatch.end_write`)
с отпечатком после записи и автором — `internal`, и запоминается; его эхо от ОС потом глотается. Сигнал по пути, который
наш акт пишет прямо сейчас, откладывается до конца записи. Порядок такта (перебрать состояния, плашка п.16):
забрать сигналы → снять, какие пути «в полёте» → забрать записки → разобрать сигналы. Акт, кончивший запись между
вторым и третьим шагом, уже положил записку (записка кладётся до снятия отметки «в полёте») — её эхо разберётся
против свежего отпечатка.

**Память.** Опрос помнит отпечатки всего дерева. Нативный режим — только недавно тронутых путей (потолок
`fs_watch_fingerprint_limit`, вытесняются самые давние); путь без памяти разбирается по сырому событию ОС. Удаление
папки нашим актом оставляет «надгробие» префикса — удаления её детей от ОС глотаются как эхо.

Состояние разбора трогает только такт менеджера (такты не накладываются — `AsyncPeriodicTimer`); из других потоков
приходят только подписки (RW-список слоя) и флаг закрытия (`Atomic`).
"""
import collections
import dataclasses
import inspect
import os

from kernel.action_context import FRAME_HANDLER, KERNEL_IDENTITY, ActionFrame, current_identity, frame_scope
from kernel.acts import names as act_names
from kernel.acts.errors import TalonError
from kernel.acts.results import (ORIGIN_EXTERNAL, ORIGIN_INTERNAL, WATCH_CREATED, WATCH_DELETED, WATCH_MODIFIED,
                                 WATCH_RENAMED, WATCH_RESCAN)
from kernel.file_watch.errors import FileWatchOwnerError
from kernel.lib.file_stamps import CREATED, DELETED, MODIFIED, diff_stamps
from kernel.tasks import detached_context, schedule_or_defer_kernel_task
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentQueue
from sync.collections_rw import ReadWriteList
from sync.tasks import TaskHandle

MODE_STARTING = 'starting'
MODE_NATIVE = 'native'
MODE_POLLING = 'polling'
MODE_CLOSED = 'closed'
#: Отпечаток папки — постоянный (так его отдаёт и `watch.stamp`): время изменения папки двигают её дети, а «папка
#: изменена» подписчику не новость.
DIR_STAMP = (None, None)
#: «Пути не было в памяти» — отличается от `None` («пути нет»).
_UNKNOWN = object()
#: Надгробий удалённых нашими актами папок — не больше этого (самые давние вытесняются).
TOMBSTONE_LIMIT = 64
_KIND_OF_DIFF = {CREATED: WATCH_CREATED, MODIFIED: WATCH_MODIFIED, DELETED: WATCH_DELETED}


@dataclasses.dataclass(frozen=True, slots=True)
class FileChange:
    """Изменение для подписчика: путь, вид (`created` / `modified` / `deleted` / `renamed` / `rescan`), папка ли
    (`None` — неизвестно), прежний путь у переименования, происхождение (`internal` — актом этого процесса, `external`
    — мимо него) и автор `internal`-изменения: имя модуля и текст id активности (`None` — вне активности)."""
    path: str
    kind: str
    is_dir: bool | None
    old_path: str | None = None
    origin: str = ORIGIN_EXTERNAL
    author_module: str | None = None
    author_activity: str | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class WriteNote:
    """Записка обёртки файловых актов: что наш акт сделал с путём и какой отпечаток стал после."""
    path: str
    kind: str
    is_dir: bool
    stamp: object
    old_path: str | None
    author_module: str | None
    author_activity: str | None
    subtree: bool = False


def _under(path, root):
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


class _ChangeEvent:
    """Событие `on_change` в духе C#: `watcher.on_change += handler` / `-= handler`."""

    __slots__ = ('_watcher',)

    def __init__(self, watcher):
        self._watcher = watcher

    def __iadd__(self, handler):
        self._watcher._subscribe(handler)
        return self

    def __isub__(self, handler):
        self._watcher._unsubscribe(handler)
        return self

    def __len__(self):
        return self._watcher._subscribers.size()


class _Subscriber:
    """Обработчик и его очередь: доставка последовательна (один потребитель на обработчик), порядок — порядок такта."""

    __slots__ = ('callback', 'queue', 'running')

    def __init__(self, callback, name):
        self.callback = callback
        self.queue = ConcurrentQueue(name)
        self.running = Atomic(0)


class KernelFileSystemWatcher:
    """Наблюдатель одного пути; создаёт `KernelFileWatch.kernel_create_fs_watcher_atomic`."""

    def __init__(self, manager, number, owner, root, recursive, on_closed=None, *, activity=None, room=None):
        self._manager = manager
        self._number = number
        self._owner = owner
        self._activity = activity                 # активность создания: от её имени идут акты (видимость)
        self._room = room
        self._root = manager.normalize(root)
        self._recursive = recursive
        self._on_closed = on_closed
        self._subscribers = ReadWriteList(f'file_watch.{number}.subscribers')
        self._event = _ChangeEvent(self)
        self._closed = Atomic(0)
        self._mode = MODE_STARTING
        self._talon = None
        self._known = collections.OrderedDict()   # путь → отпечаток (нативный режим, недавно тронутые)
        self._tombstones = collections.deque(maxlen=TOMBSTONE_LIMIT)
        self._pending = collections.OrderedDict() # путь → отложенные сырые события («в полёте»)
        self._tree = None                         # путь → отпечаток (опрос, всё место)
        self._ticks_to_poll = 0
        self._ready = ()                          # пути сигналов, готовые к разбору в этом такте (фаза 1 → 2)
        self._scan = None                         # (пути «в полёте», обход) этого такта (фаза 1 → 2)

    # --- поверхность ---

    @property
    def number(self):
        return self._number

    @property
    def owner(self):
        return self._owner

    @property
    def activity(self):
        """Активность, в контексте которой наблюдатель создан (`None` — вне активности); от её имени идут акты."""
        return self._activity

    @property
    def room(self):
        return self._room

    @property
    def path(self):
        return self._root

    @property
    def recursive(self):
        return self._recursive

    @property
    def mode(self):
        return MODE_CLOSED if self.closed else self._mode

    @property
    def closed(self):
        return self._closed.get() != 0

    @property
    def on_change(self):
        return self._event

    @on_change.setter
    def on_change(self, value):
        # `+=` / `-=` возвращают то же событие и присваивают его обратно; чужое значение — ошибка, не подмена.
        if value is not self._event:
            raise TypeError('on_change меняется только через += и -= (обработчик — async def от FileChange)')

    def close(self):
        """Закрыть наблюдатель: подписчики больше ничего не получат; наблюдение ОС снимет ближайший такт."""
        self._check_owner('закрыть')
        self._close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def debug_snapshot(self):
        return {'number': self._number, 'owner': self._owner, 'path': self._root, 'recursive': self._recursive,
                'mode': self.mode, 'subscribers': self._subscribers.size(), 'known': len(self._known),
                'pending': len(self._pending), 'tree': None if self._tree is None else len(self._tree)}

    # --- владелец и подписки ---

    def _check_owner(self, action):
        caller = current_identity()
        if caller not in (self._owner, KERNEL_IDENTITY):
            raise FileWatchOwnerError(f'наблюдатель «{self._root}» принадлежит модулю «{self._owner}»; '
                                      f'модуль «{caller}» не может его {action}')

    def _subscribe(self, handler):
        self._check_owner('подписать')
        if not (inspect.iscoroutinefunction(handler)
                or inspect.iscoroutinefunction(getattr(type(handler), '__call__', None))):
            raise TypeError(f'обработчик on_change — async def от FileChange, получено {type(handler).__name__}')
        self._subscribers.append(_Subscriber(handler, f'file_watch.{self._number}.queue'))

    def _unsubscribe(self, handler):
        self._check_owner('отписать')
        self._subscribers.remove_first_where(lambda sub: sub.callback == handler)

    def _close(self):
        if self._closed.compare_exchange(0, 1) != 0:
            return False
        self._subscribers.clear()
        self._manager._watcher_closed(self)
        if self._on_closed is not None:
            self._on_closed()
        return True

    # --- такт (зовёт только менеджер, последовательно) ---

    def covers(self, path):
        if path is None:
            return False
        if path == self._root:
            return True
        parent = os.path.dirname(path)
        if self._recursive:
            return _under(path, self._root)
        return parent == self._root

    async def _finish_async(self):
        """Закрыт: снять наблюдение ОС (талон в карантине владельца — снимать в его кадре)."""
        talon, self._talon = self._talon, None
        if talon is None:
            return
        try:
            await self._manager._run_act_async(self, act_names.FS_WATCH_FINISH_ACT_NAME, talon)
        except TalonError:
            pass                    # карантин владельца уже снят выгрузкой модуля — наблюдение ОС погашено с ним

    def _failed(self):
        """Такт этого наблюдателя упал (менеджер уже оповестил): сырые события и отложенное сброшены; нативное
        наблюдение — заново со следующего такта (талон мог погаснуть вместе с карантином)."""
        self._pending.clear()
        self._ready = ()
        self._scan = None
        if self._mode == MODE_NATIVE:
            self._talon = None
            self._mode = MODE_STARTING

    async def _start_async(self):
        try:
            self._talon = await self._manager._run_act_async(self, act_names.FS_WATCH_BEGIN_ACT_NAME,
                                                             self._root, self._recursive)
            self._mode = MODE_NATIVE
        except OSError:
            # Нет механизма (ENOTSUP), нет пути, лимиты ОС — запасной режим; первый обход только запоминает место.
            self._mode = MODE_POLLING
            self._tree = await self._scan_async()
            self._ticks_to_poll = self._manager.poll_every

    async def _prepare_async(self):
        """Фаза 1 такта (до записок): забрать сигналы ОС и снять, какие из их путей «в полёте»; в опросе — обойти
        место и снять «в полёте» до обхода. `False` — наблюдатель закрыт и снят, фазы 2 не будет."""
        if self.closed:
            await self._finish_async()
            return False
        self._ready = ()
        self._scan = None
        if self._mode == MODE_STARTING:
            await self._start_async()
            return True
        manager = self._manager
        if self._mode == MODE_NATIVE:
            raw = await manager._run_act_async(self, act_names.FS_WATCH_NEXT_ACT_NAME, self._talon)
            for event in raw:
                event = event._replace(path=manager.normalize(event.path),
                                       old_path=None if event.old_path is None else manager.normalize(event.old_path))
                self._pending.setdefault(event.path, []).append(event)
            self._ready = tuple(path for path in self._pending if not manager.in_flight(path))
            return True
        self._ticks_to_poll -= 1
        if self._ticks_to_poll <= 0:
            self._ticks_to_poll = manager.poll_every
            flying = manager.in_flight_paths()
            self._scan = (flying, await self._scan_async())
        return True

    def _settle(self, notes):
        """Фаза 2 такта (после записок): записки → `internal`, сигналы и обход → по отпечаткам; доставить."""
        if self.closed:
            return
        notes = [note for note in notes if self.covers(note.path) or self.covers(note.old_path)]
        out = [self._from_note(note) for note in notes]
        self._remember_notes(notes)
        if self._mode == MODE_NATIVE:
            resolved = set()
            for path in self._ready:
                if path in resolved or path not in self._pending:
                    continue
                out.extend(self._resolve(path, self._pending.pop(path), resolved))
        elif self._scan is not None:
            out.extend(self._diff_scan(notes, *self._scan))
        self._ready = ()
        self._scan = None
        self._deliver(out)

    def _resolve(self, path, events, resolved):
        """Сырые события пути за такт → изменения для подписчиков (по отпечатку сейчас против известного)."""
        resolved.add(path)
        if any(event.kind == WATCH_RESCAN for event in events):
            self._known.clear()
            return [FileChange(self._root, WATCH_RESCAN, True)]
        last = events[-1]
        if last.origin is not None:
            # Затеняющий сам видел запись (модуль файлов на своих дисках): отдать как есть, отпечаток не нужен.
            return [FileChange(event.path, event.kind, event.is_dir, event.old_path, event.origin,
                               event.author_module, event.author_activity) for event in events]
        is_dir = next((event.is_dir for event in reversed(events) if event.is_dir is not None), None)
        if last.kind == WATCH_RENAMED and last.old_path is not None and last.old_path in self._pending:
            older = self._pending.pop(last.old_path)
            resolved.add(last.old_path)
            events = older + events
        old_path = last.old_path if last.kind == WATCH_RENAMED else None
        now = self._stamp(path, is_dir)
        before = self._known.get(path, _UNKNOWN)
        if old_path is not None:
            old_now = self._stamp(old_path, is_dir)
            old_before = self._known.get(old_path, _UNKNOWN)
            self._remember(old_path, old_now)
            self._remember(path, now)
            if old_before is None and before == now:
                return []                                  # наше переименование — эхо
            if old_now is None and now is not None:
                return [FileChange(path, WATCH_RENAMED, is_dir, old_path)]
        self._remember(path, now)
        kind = self._kind(before, now, events, path)
        return [] if kind is None else [FileChange(path, kind, is_dir)]

    def _kind(self, before, now, events, path):
        if before is _UNKNOWN:
            if now is None:
                if self._buried(path):
                    return None                            # ребёнок папки, удалённой нашим актом, — эхо
                return None if events[0].kind == WATCH_CREATED else WATCH_DELETED
            return WATCH_CREATED if events[0].kind in (WATCH_CREATED, WATCH_RENAMED) else WATCH_MODIFIED
        if before == now:
            return None                                    # изменение уже известно — эхо
        if before is None:
            return WATCH_CREATED
        if now is None:
            return WATCH_DELETED
        return WATCH_MODIFIED

    def _buried(self, path):
        return any(_under(path, prefix) for prefix in self._tombstones)

    def _stamp(self, path, is_dir=None):
        stamp = self._manager.stamp(path)
        return None if stamp is None else tuple(stamp)

    def _remember(self, path, stamp):
        known = self._known
        known[path] = stamp
        known.move_to_end(path)
        limit = self._manager.fingerprint_limit
        while len(known) > limit:
            known.popitem(last=False)

    # --- записки обёртки ---

    def _from_note(self, note):
        return FileChange(note.path, note.kind, note.is_dir, note.old_path, ORIGIN_INTERNAL, note.author_module,
                          note.author_activity)

    def _note_stamp(self, note):
        return None if note.stamp is None else tuple(note.stamp)

    def _remember_notes(self, notes):
        for note in notes:
            stamp = self._note_stamp(note)
            if note.old_path is not None:
                self._remember_both(note.old_path, None)
            if note.subtree and note.kind == WATCH_DELETED:
                self._tombstones.append(note.path)
                for path in [p for p in self._known if _under(p, note.path)]:
                    self._known[path] = None              # дети удалены нами же — их удаление от ОС будет эхом
                if self._tree is not None:
                    for path in [p for p in self._tree if _under(p, note.path)]:
                        del self._tree[path]
            self._remember_both(note.path, stamp)

    def _remember_both(self, path, stamp):
        if self._tree is not None:
            if stamp is None:
                self._tree.pop(path, None)
            else:
                self._tree[path] = stamp
        else:
            self._remember(path, stamp)

    # --- запасной режим ---

    async def _scan_async(self):
        """Отпечатки места обходом `fs.tree.*`: папка — она и её содержимое; файл (или пути пока нет) — через папку
        с отбором по имени."""
        manager = self._manager
        try:
            entries = await manager._tree_async(self, self._root, self._recursive)
            tree = {self._root: DIR_STAMP}
            base, only = self._root, None
        except NotADirectoryError:
            tree, base, only = {}, os.path.dirname(self._root), os.path.basename(self._root)
            entries = None
        except FileNotFoundError:
            tree, base, only = {}, os.path.dirname(self._root), os.path.basename(self._root)
            entries = None
        if entries is None:
            try:
                entries = await manager._tree_async(self, base, False)
            except (FileNotFoundError, NotADirectoryError):
                return tree                                # нет и папки — пусто; появится — увидим
        for entry in entries:
            if only is not None and manager.normalize(os.path.join(base, entry.path)) != self._root:
                continue
            path = manager.normalize(os.path.join(base, entry.path))
            tree[path] = DIR_STAMP if entry.is_dir else (entry.size, entry.mtime_ns)
        return tree

    def _diff_scan(self, notes, flying, current):
        """Обход против памяти. Пути, тронутые нашими актами в этом такте или «в полёте» до либо после обхода, в этот
        раз не судятся: обход мог застать их до записи, а записка уже сказала правду; внешнее изменение после — увидит
        следующий обход."""
        skip = {note.path for note in notes} | {note.old_path for note in notes if note.old_path}
        flying = set(flying) | self._manager.in_flight_paths()
        previous = self._tree
        out = []
        for path, kind in diff_stamps(previous, current):
            if path in skip or any(_under(path, f) for f in flying):
                continue
            stamp = current.get(path) if kind != DELETED else previous.get(path)
            out.append(FileChange(path, _KIND_OF_DIFF[kind], stamp == DIR_STAMP))
        merged = dict(current)
        for path in list(skip) + [p for p in set(previous) | set(current) if any(_under(p, f) for f in flying)]:
            if path in previous:
                merged[path] = previous[path]
            else:
                merged.pop(path, None)
        self._tree = merged
        return out

    # --- доставка ---

    def _deliver(self, changes):
        if not changes or self.closed:
            return
        for sub in self._subscribers.snapshot():
            for change in changes:
                sub.queue.enqueue(change)
            self._kick(sub)

    def _kick(self, sub):
        if sub.running.compare_exchange(0, 1) != 0:
            return                                         # потребитель уже работает — заберёт и это
        kernel = self._manager._kernel
        handle = TaskHandle(f'file_watch:{self._owner}:{getattr(sub.callback, "__name__", "?")}')
        schedule_or_defer_kernel_task(kernel, handle, self._consume_async, (sub,), context=detached_context(),
                                      reason=f'доставке изменений наблюдателя «{self._root}»')

    async def _consume_async(self, sub):
        """Единственный потребитель очереди обработчика: выгрести всё по порядку; опустевшую очередь отпустить и
        перепроверить (изменение, положенное между выгребанием и отпуском, иначе ждало бы следующего такта)."""
        manager = self._manager
        try:
            while True:
                for change in sub.queue.drain():
                    if self.closed:
                        sub.running.set(0)
                        return
                    with frame_scope(ActionFrame(kind=FRAME_HANDLER, module=self._owner,
                                                 entity=f'fs_watch:{self._root}')):
                        try:
                            await sub.callback(change)
                        except Exception as error:      # граница чужого кода: доклад воронкой с виновником
                            if not manager._report_handler_error(self, sub, error):
                                raise
                sub.running.set(0)
                if sub.queue.size() == 0 or sub.running.compare_exchange(0, 1) != 0:
                    return
        except BaseException:
            sub.running.set(0)                         # строгий режим или отмена: следующий такт поднимет нового
            raise
