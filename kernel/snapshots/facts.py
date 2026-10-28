# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сборщик внешних фактов и перечней процессов (ТЗ 1.15 §1 п.10, §2.6; записка §5.7).

Один на подсистему; живёт, пока есть хоть один контекст захвата с непустыми `facts` или `processes != none`.
Такт — `AsyncPeriodicTimer` слоя с периодом = минимум по живым контекстам (`facts_period`, иначе настройка ядра
`snapshot_facts_period`); смена периода — новый таймер вместо старого. Такт зовёт акты `sys.memory.info`,
`sys.cpu_count` (по запросу) и перечни процессов по объединению режимов живых контекстов, кладёт слепок `Facts` в
ячейку `Atomic` и пишет разность перечней с прошлым тактом в журнал (`process_appeared`/`process_disappeared`).
Кадр берёт слепок из ячейки — ни одного акта под замком.

Цикла до сигнала «цикл запущен» может не быть: тогда таймер ждёт сигнала (`on_event_loop_attached`); контексты без
фактов и процессов сборщика не будят вовсе.

Режим `all` (ТЗ 1.15е §2.10; вердикт §8 В4): перечень процессов **сети** — запрос `processes.list` всему дереву
из такта (задача цикла вне замка), каждый мир отвечает своим перечнем, слепок складывается по мирам: процессы чужих
миров — под именем мира (`world:<идентичность>/<имя>`), ключ — (мир, pid): pid-ы контейнеров — из чужих пространств
имён. Не собралось к дедлайну (не дольше периода) — слепок несёт, что пришло, плюс WARNING `snapshots.facts_partial`:
факты — наблюдение, кадр ждать не должен (канон 090: «родитель детей не ждёт»).
"""
import collections

from kernel import system_acts
from kernel.acts import names as act_names
from kernel.acts.results import ProcessInfo
from kernel.channels.errors import ReplyError
from kernel.channels.scopes import SCOPE_TREE
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from kernel.snapshots.model import (FACT_CPU_COUNT, FACT_MEMORY, PROCESSES_ALL, PROCESSES_CHILD_PROCESSES,
                                    PROCESSES_CHILD_WORLDS, PROCESSES_NONE)
from kernel.tasks import spawn_detached_kernel_task, stop_kernel_timer_async
from sync.atomic import Atomic
from sync.timers import AsyncPeriodicTimer

#: Слепок одного такта: время сбора, память `(всего, доступно)` или `None`, число процессоров или `None`, перечни
#: процессов по режимам: режим → {pid: ProcessInfo}.
Facts = collections.namedtuple('Facts', 'time memory cpu_count processes')
#: Имя дочернего мира в перечне режима «дочерние миры»; префикс имени процесса чужого мира в режиме `all`.
WORLD_NAME_PREFIX = 'world:'
#: Вид запроса перечня процессов сети (ТЗ 1.15е §2.10): обработчик у каждого мира отвечает кортежем `ProcessInfo`.
PROCESSES_REQUEST = 'processes.list'


#: Ключ серии пропусков для миров, недосчитанных переписью (имени у них нет).
PENDING_WORLDS = '<недосчитанные>'


def world_text(world):
    return '/'.join(str(part) for part in world)


class FactsState:
    """Снимок состояния сборщика (диагностика, тесты): число сборов, работает ли, последний слепок."""

    __slots__ = ('collections', 'running', 'facts')

    def __init__(self, collections_count, running, facts):
        self.collections = collections_count
        self.running = running
        self.facts = facts

    def pids(self, mode):
        """Множество pid последнего перечня режима (пусто, если режим не собирался)."""
        if self.facts is None:
            return frozenset()
        return frozenset(self.facts.processes.get(mode, {}))

    def __repr__(self):
        return f'FactsState(collections={self.collections}, running={self.running})'


class FactsCollector:
    """Таймер + ячейка слепка + разность перечней; управление — `reconfigure(contexts)` под `KernelLock`."""

    def __init__(self, kernel, hooks, default_period, notify):
        self._kernel = kernel
        self._hooks = hooks
        self._default_period = default_period
        self._notify = notify
        self._timer = None
        self._period = None
        self._facts = Atomic(None)
        self._collections = Atomic(0)
        self._loop = None
        #: Что собирать — пересчитывается при каждом изменении контекстов; читает такт.
        self._wanted = Atomic(((), frozenset()))        # (имена фактов, режимы процессов)
        self._previous = {}                             # режим → {pid: ProcessInfo} прошлого такта
        #: Мир → пропусков перечня процессов подряд. Пишет и читает только такт таймера (вызовы не накладываются,
        #: `AsyncPeriodicTimer`) — разделяемым состоянием не является.
        self._misses = {}

    # --- управление (под KernelLock) ---

    def reconfigure(self, settings_list):
        """Пересчитать, что и как часто собирать, по настройкам живых контекстов; запустить/перезапустить/остановить."""
        facts = set()
        modes = set()
        period = None
        for settings in settings_list:
            facts.update(settings.facts)
            if settings.processes != PROCESSES_NONE:
                modes.add(settings.processes)
            if settings.facts or settings.processes != PROCESSES_NONE:
                own = settings.facts_period if settings.facts_period is not None else self._default_period
                period = own if period is None else min(period, own)
        self._wanted.set((tuple(sorted(facts)), frozenset(modes)))
        if period is None:
            self._stop_timer()
            return
        if self._timer is not None and self._period == period:
            return
        self._stop_timer()
        self._period = period
        self._timer = AsyncPeriodicTimer(period, self._tick_async, name='snapshots.facts', sanity=self._kernel.is_alive,
                                         on_error=self._tick_failed)
        loop = self._loop
        if loop is not None:
            self._timer.start(loop, spawn=spawn_detached_kernel_task)
            self._timer.poke()                             # первый слепок — сразу, не через период

    def on_event_loop_attached(self, loop):
        self._loop = loop
        if self._timer is not None and not self._timer.is_running():
            self._timer.start(loop, spawn=spawn_detached_kernel_task)
            self._timer.poke()
            return 1
        return 0

    def _stop_timer(self):
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
            self._period = None

    def stop(self):
        self._stop_timer()

    async def stop_async(self):
        """Штатная остановка: такт сборщика в полёте отменяется и дожидается (ТЗ `TZ_kernel_settings_storage_and_timers`
        §5)."""
        timer = self._timer
        await stop_kernel_timer_async(self._kernel, timer)
        self._stop_timer()

    # --- чтение ---

    def facts(self):
        return self._facts.get()

    def state(self):
        return FactsState(self._collections.get(), self._timer is not None, self._facts.get())

    # --- такт (задача цикла, вне замков) ---

    def _tick_failed(self, error):
        self._notify(SEVERITY_ERROR, 'snapshots.facts_failed', f'сбор внешних фактов упал: {error!r}')

    async def _tick_async(self, woken):
        names, modes = self._wanted.get()
        acts = self._kernel.acts
        memory = cpu_count = None
        if FACT_MEMORY in names:
            info = acts.kernel_get_act_atomic(act_names.MEMORY_ACT_NAME).run().value
            memory = tuple(info) if info is not None else None
        if FACT_CPU_COUNT in names:
            cpu_count = self._kernel.cpu_count
        processes = {}
        if modes:
            processes = await self._list_processes_async(acts, modes)
        if PROCESSES_ALL in modes:
            processes[PROCESSES_ALL].update(await self._network_processes_async())
        now = system_acts.local_datetime()
        self._facts.set(Facts(now, memory, cpu_count, processes))
        self._collections.increment()
        self._diff(processes, now)

    async def _network_processes_async(self):
        """Процессы остальных миров сети — запросом дереву; ключи — (мир, pid), имена — с префиксом мира."""
        channels = self._kernel.channels
        if not channels.world_channels():
            return {}
        deadline = min(self._period or self._default_period, self._kernel.settings.request_deadline)
        outcome = await channels.kernel_request_async(PROCESSES_REQUEST, None, scope=SCOPE_TREE, deadline=deadline)
        out = {}
        failed = []
        for world, listing in outcome.replies.items():
            text = world_text(world)
            if isinstance(listing, ReplyError):
                failed.append((text, str(listing)))
                continue
            for item in listing:
                info = ProcessInfo(*item)
                out[(text, info.pid)] = info._replace(name=f'{WORLD_NAME_PREFIX}{text}/{info.name}')
        self._note_misses(outcome, failed)
        return out

    def _note_misses(self, outcome, failed):
        """Пропуски миров этого такта (ТЗ 1.15ж, пакет 6.25): серия одного мира короче настройки
        `snapshot_facts_partial_streak` — INFO, длиннее или равна — WARNING; ответивший мир серию обнуляет."""
        missed = [str(name) for name in outcome.missing] + [text for text, _reason in failed]
        if outcome.pending:
            missed.append(PENDING_WORLDS)               # недосчитанные миры безымянны — одна серия на всех
        self._misses = {name: self._misses.get(name, 0) + 1 for name in missed}
        if not missed:
            return
        streak = self._kernel.settings.snapshot_facts_partial_streak
        severity = SEVERITY_WARNING if max(self._misses.values()) >= streak else SEVERITY_INFO
        reasons = [f'{text}: {reason}' for text, reason in failed]
        self._notify(severity, 'snapshots.facts_partial',
                     f'перечень процессов сети неполон: не ответили каналы {list(outcome.missing)}, недосчитались '
                     f'миров {outcome.pending}, ответили ошибкой {reasons}; пропусков подряд {dict(self._misses)} '
                     f'(WARNING — от {streak})')

    async def list_processes_async(self, request, source):
        """Обработчик запроса `processes.list` (ТЗ 1.15е §2.10): процессы своего мира — кортежем записей."""
        listing = await self._machine_processes_async(self._kernel.acts)
        return tuple(tuple(info) for info in listing)

    @staticmethod
    async def _machine_processes_async(acts):
        """Процессы машины асинхронным близнецом акта (обход — ввод-вывод; ТЗ 1.15ж, пакет 6.10): атомарно перечень
        читают из слепка фактов, который кладёт этот такт."""
        twin = acts.kernel_get_act_atomic(act_names.async_twin(act_names.PROCESS_LIST_ACT_NAME))
        return (await twin.run_async(('parent', 'path'))).value

    async def _list_processes_async(self, acts, modes):
        out = {}
        if PROCESSES_CHILD_WORLDS in modes:
            own = system_acts.pid()
            worlds = {}
            for room_id, pid in self._kernel.rooms.child_pids():
                worlds[pid] = ProcessInfo(pid, f'{WORLD_NAME_PREFIX}{room_id.value}', system_acts.process_start_token(pid),
                                          own, None)
            out[PROCESSES_CHILD_WORLDS] = worlds
        if PROCESSES_CHILD_PROCESSES in modes or PROCESSES_ALL in modes:
            listing = await self._machine_processes_async(acts)
            if PROCESSES_ALL in modes:
                out[PROCESSES_ALL] = {info.pid: info for info in listing}
            if PROCESSES_CHILD_PROCESSES in modes:
                own = system_acts.pid()
                out[PROCESSES_CHILD_PROCESSES] = {info.pid: info for info in listing if info.parent == own}
        return out

    def _diff(self, processes, now):
        previous = self._previous
        for mode, listing in processes.items():
            before = previous.get(mode, {})
            for pid, info in listing.items():
                if pid not in before:
                    self._hooks.note_process(True, mode, info, now)
            for pid, info in before.items():
                if pid not in listing:
                    self._hooks.note_process(False, mode, info, now)
        self._previous = processes


__all__ = ['FactsCollector', 'FactsState', 'Facts', 'WORLD_NAME_PREFIX', 'PROCESSES_REQUEST', 'world_text']
