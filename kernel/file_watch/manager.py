# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подсистема наблюдения за файловой системой (ТЗ `TZ_kernel_fs_watcher` часть 1; решения владельца 24.10).

Зачем. Модулям нужен один наблюдатель изменений файлов на всю систему — и для настоящей ФС, и для того, что модуль
затеняет (виртуальные диски модуля файлов). Ядро выдаёт объект `KernelFileSystemWatcher`
(`kernel_create_fs_watcher_atomic`), модуль подписывает обработчики на `on_change`. Наблюдатель зовёт только
публичные акты `fs.watch.*` и `fs.tree.*` — поэтому любой модуль, затеняющий `fs.*`, автоматически наблюдаем.

Устройство. Один такт на все наблюдатели (`AsyncPeriodicTimer`, период `fs_watch_tick_ms`; такты не накладываются —
разбор «прошлое → новое» последователен по построению). Такт в две фазы: (1) каждый наблюдатель забирает сигналы ОС
и снимает, какие пути «в полёте» (в опросе — обходит место); (2) записки обёртки файловых актов забираются один раз
и раздаются наблюдателям, каждый разбирает своё и доставляет подписчикам. Записки и отметки «в полёте» кладёт обёртка
файловых актов ядра (`begin_write` / `end_write`, `kernel/acts/builtin/fs`): записка — до снятия отметки, поэтому
между фазами записка либо уже лежит, либо путь ещё «в полёте» (`watcher.py`, порядок такта).

Владение. Объект знает имя модуля-создателя; через `ModuleContext` создание пишется в журнал регистраций модуля, и
при выгрузке ядро закрывает его наблюдателей само. Потолок живых наблюдателей на модуль — `fs_watch_limit`.
"""
#: MECHANISM: Наблюдатель файловой системы ядра
import asyncio
import os

from kernel import system_acts
from kernel.action_context import (FRAME_TASK, ActionFrame, action_context_snapshot, current_identity, frame_scope,
                                   module_of_identity)
from kernel.acts import names as act_names
from kernel.atomic import atomic_operation
from kernel.file_watch.errors import FileWatchLimitError
from kernel.blocks.manager import normalize_path
from kernel.file_watch.watcher import KernelFileSystemWatcher, WriteNote
from kernel.acts.errors import ActRefusedError, ActVetoedError, TalonError
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.subsystem import KernelSubsystem
from kernel.tasks import spawn_detached_kernel_task
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict, ConcurrentQueue
from sync.collections_rw import ReadWriteDict
from sync.timers import AsyncPeriodicTimer

#: Миллисекунд в секунде — перевод настроек периодов в секунды таймера.
MS_PER_SECOND = 1000
#: Отказы, которые такт ждёт от одного наблюдателя: внешний мир (включая отказ прав), погашенный карантин владельца,
#: отказ и вето затеняющего. Прочее — поломка кода, пусть падает.
WATCHER_FAILURES = (OSError, TalonError, ActRefusedError, ActVetoedError)


class KernelFileWatch(KernelSubsystem):
    """Реестр наблюдателей, такт, учёт записей «в полёте» и записок обёртки файловых актов."""

    def __init__(self, kernel):
        super().__init__(kernel, 'file_watch')
        settings = kernel.settings
        self._period = settings.fs_watch_tick_ms / MS_PER_SECOND
        self._poll_every = max(1, round(settings.fs_watch_poll_ms / settings.fs_watch_tick_ms))
        self._fingerprint_limit = settings.fs_watch_fingerprint_limit
        self._limit = settings.fs_watch_limit
        self._watchers = ReadWriteDict('file_watch.watchers')        # номер → наблюдатель (до снятия тактом)
        self._serial = Atomic(0)
        self._open = Atomic(0)                                      # открытых наблюдателей — быстрый путь обёртки
        self._flying = ConcurrentDict('file_watch.in_flight')       # путь → сколько наших записей сейчас идёт
        self._notes = ConcurrentQueue('file_watch.notes')
        self._sessions = ConcurrentDict('file_watch.sessions')     # талон пишущей сессии → путь
        self._stamp_act = None
        self._case_insensitive_paths = False
        self._timer = None

    # --- сборка ---

    def _start(self):
        # Приватный акт отпечатка — берётся при старте под идентичностью ядра (зовут его и из кадров модулей).
        acts = self._kernel.acts
        self._stamp_act = acts.kernel_get_act_atomic(act_names.WATCH_STAMP_ACT_NAME)
        # Регистр путей — по акту `sys.platform`, как у менеджера блоков (вердикт по A-06), а не по ОС исполнения.
        self._case_insensitive_paths = acts.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run().value.system == 'Windows'
        self._timer = AsyncPeriodicTimer(self._period, self._tick_async, name='file_watch.tick',
                                         sanity=self._kernel.is_alive, on_error=self._tick_failed)

    def _on_event_loop_attached(self, loop):
        self._timer.start(loop, spawn=spawn_detached_kernel_task)
        return 0

    async def _shutdown_async(self):
        """Такт в полёте — до снятия актов (запуск 27.10: остановка таймера флагом не останавливает начатый такт, и он
        доходил до актов уже после снятия их менеджера). Остановить таймер, отменить идущий такт и дождаться его:
        отменённый такт сворачивается на ближайшем ожидании, раньше одного периода; не свернулся за период —
        `WaitExhaustedError` наверх, остановка ядра докладывает её и доводится до конца."""
        timer = self._timer
        if timer is None or timer.handle is None:
            return
        timer.stop()
        handle = timer.handle
        handle.cancel()
        try:
            await handle.result_within_async(self._period, system_acts.monotonic, alive=self._kernel.is_alive)
        except asyncio.CancelledError:
            if not handle.is_done():
                raise                                   # отменяют саму остановку, а не такт
        # Такт до отмены успел упасть — его ошибку уже доложил `on_error`; здесь она не нужна второй раз.

    def _shutdown(self):
        timer = self._timer
        if timer is not None and timer.is_running():
            timer.stop()
        for watcher in self._watchers.values_snapshot():
            watcher._close()

    # --- настройки для наблюдателей ---

    @property
    def poll_every(self):
        """Обход в запасном режиме — раз в столько тактов (`fs_watch_poll_ms` / `fs_watch_tick_ms`)."""
        return self._poll_every

    @property
    def fingerprint_limit(self):
        return self._fingerprint_limit

    # --- двери ---

    @atomic_operation('file_watch.create_watcher')
    def kernel_create_fs_watcher_atomic(self, path, recursive=False, *, on_closed=None):
        """Наблюдатель одного пути от имени вызывающего модуля: папка (`recursive` — с подпапками) или файл; путь —
        любой непустой, как у файловых актов (куда он ведёт — решает затенение: диск с буквой `Ъ:` модуля файлов, путь
        настоящей ФС), может пока не существовать (тогда — запасной режим до появления). Активность из контекста
        создания запоминается: акты наблюдателя идут от её имени — видно ровно то, что видел создатель (приватный диск
        агента; решение владельца 24.10). Наблюдение ставит первый такт."""
        if not isinstance(path, str) or not path:
            raise ValueError(f'путь наблюдателя — непустая строка, получено {path!r}')
        if not isinstance(recursive, bool):
            raise TypeError(f'recursive — bool, получено {type(recursive).__name__}')
        owner = current_identity()
        alive = sum(1 for w in self._watchers.values_snapshot() if w.owner == owner and not w.closed)
        if alive >= self._limit:
            raise FileWatchLimitError(f'модуль «{owner}»: потолок наблюдателей fs_watch_limit={self._limit} исчерпан')
        creator = next((frame for frame in reversed(action_context_snapshot()) if frame.activity is not None), None)
        number = self._serial.increment() + 1
        watcher = KernelFileSystemWatcher(self, number, owner, path, recursive, on_closed,
                                          activity=None if creator is None else creator.activity,
                                          room=None if creator is None else creator.room)
        self._watchers.set(number, watcher)
        self._open.increment()
        return watcher

    @atomic_operation('file_watch.close_watcher')
    def kernel_close_fs_watcher_atomic(self, number):
        """Закрыть наблюдатель по номеру (снятие за модулем при выгрузке); `False` — уже закрыт или снят."""
        found, watcher = self._watchers.try_get(number)
        return found and watcher._close()

    @atomic_operation('file_watch.close_all_of')
    def kernel_close_all_fs_watchers_of_atomic(self, module):
        """Закрыть все открытые наблюдатели модуля → сколько закрыто (страховочная зачистка по владельцу)."""
        owner = module.casefold()
        return sum(1 for w in self._watchers.values_snapshot() if w.owner == owner and w._close())

    def _watcher_closed(self, watcher):
        self._open.decrement()

    # --- обёртка файловых актов ---

    def active(self):
        """Есть ли открытые наблюдатели: нет — обёртка не платит ни отпечатками, ни учётом."""
        return self._open.get() > 0

    def stamp(self, path):
        """Отпечаток пути `FileStamp | None` приватным атомарным актом `watch.stamp`."""
        return self._stamp_act.run(path).value

    def normalize(self, path):
        """Путь для сравнения (`normalize_path` менеджера блоков: без диска, регистр — по платформе); не абсолютный по
        правилу ОС (диск модуля с буквой `Ъ:`, относительный) — только схлопнуть разделители и `..`, регистр не
        трогается: такой путь ведёт затеняющий, его правила регистра ядру не известны."""
        if not isinstance(path, str) or not path:
            return path
        if not os.path.isabs(path):
            return os.path.normpath(path)
        return normalize_path(path, self._case_insensitive_paths)

    def begin_write(self, paths):
        for path in paths:
            self._flying.add(self.normalize(path), 1)

    def end_write(self, paths, notes):
        """Записки — в очередь, потом снять отметки «в полёте» (порядок — условие разбора эха, `watcher.py`)."""
        for note in notes:
            self._notes.enqueue(note)
        for path in paths:
            self._flying.update_or_remove(self.normalize(path), _decrement)

    def note(self, path, kind, is_dir, stamp, author, old_path=None, subtree=False):
        """Записка об изменении нашим актом: путь, вид, папка ли, отпечаток после, автор `(модуль, id активности)`."""
        module, activity = author
        return WriteNote(self.normalize(path), kind, is_dir, stamp, None if old_path is None else self.normalize(old_path),
                         module, activity, subtree)

    def remember_session(self, talon, path):
        """Пишущая сессия открыта: её шаги записи придут с талоном, а путь нужен учёту."""
        self._sessions.set(talon, path)

    def session_path(self, talon):
        found, path = self._sessions.try_get(talon)
        return path if found else None

    def forget_session(self, talon):
        self._sessions.try_remove(talon)

    def in_flight(self, path):
        """Пишет ли наш акт этот путь или папку над ним прямо сейчас."""
        current = path
        while True:
            found, count = self._flying.try_get(current)
            if found and count > 0:
                return True
            parent = os.path.dirname(current)
            if parent == current:
                return False
            current = parent

    def in_flight_paths(self):
        return frozenset(self._flying.keys_snapshot())

    # --- такт ---

    async def _tick_async(self, woken):
        watchers = self._watchers.values_snapshot()
        if not watchers:
            self._notes.drain()                             # наблюдателей нет — записки некому
            return
        live = []
        for watcher in watchers:
            try:
                prepared = await watcher._prepare_async()
            except WATCHER_FAILURES as error:
                # Отказ внешнего мира или затеняющего у одного наблюдателя — не повод остановить остальных.
                self._notify(SEVERITY_WARNING, 'file_watch.watcher_failed',
                             f'наблюдатель «{watcher.path}» модуля «{watcher.owner}»: {type(error).__name__}: {error}')
                watcher._failed()
                continue
            if prepared:
                live.append(watcher)
            else:
                self._watchers.try_remove(watcher.number)
        notes = tuple(self._notes.drain())
        for watcher in live:
            watcher._settle(notes)

    def _tick_failed(self, error):
        self._notify(SEVERITY_ERROR, 'file_watch.tick_failed', f'такт наблюдателя ФС упал: {error!r}')

    # --- акты в кадре владельца ---

    async def _run_act_async(self, watcher, name, *args):
        """Публичный акт (асинхронный двойник) в кадре модуля-владельца и активности создания наблюдателя: затенение,
        гейты, карантин и видимость (приватные диски) — его."""
        frame = ActionFrame(kind=FRAME_TASK, module=module_of_identity(watcher.owner), activity=watcher.activity,
                            room=watcher.room, entity='file_watch')
        with frame_scope(frame):
            act = self._kernel.acts.kernel_get_act_atomic(act_names.async_twin(name))
            return (await act.run_async(*args)).value

    async def _tree_async(self, watcher, root, recursive):
        """Весь обход `fs.tree.*` с отпечатками → список записей."""
        talon = await self._run_act_async(watcher, act_names.FS_TREE_BEGIN_ACT_NAME, root, recursive, True)
        entries = []
        try:
            while True:
                batch = await self._run_act_async(watcher, act_names.FS_TREE_NEXT_ACT_NAME, talon)
                if not batch:
                    return entries
                entries.extend(batch)
        finally:
            await self._run_act_async(watcher, act_names.FS_TREE_FINISH_ACT_NAME, talon)

    def _report_handler_error(self, watcher, sub, error):
        """Обработчик `on_change` упал: доклад воронкой 080 с виновником-владельцем → продолжать ли доставку."""
        from kernel.errors.boundary import report_boundary
        from kernel.errors.kinds import ErrorKind
        where = f'обработчик on_change наблюдателя «{watcher.path}» ({getattr(sub.callback, "__name__", "?")})'
        if self._kernel.errors_or_none is None:
            self._notify(SEVERITY_ERROR, 'file_watch.handler_failed', f'{where} упал: {type(error).__name__}: {error}')
            return True
        return report_boundary(self._kernel, error, ErrorKind.EVENT_HANDLER_ERROR, culprit=watcher.owner, where=where)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update(watchers=[w.debug_snapshot() for w in self._watchers.values_snapshot()],
                        in_flight=self._flying.size(), notes=self._notes.size())
        return snapshot


def _decrement(found, count):
    if not found:
        return False, None
    count -= 1
    return count > 0, count
