# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelRoomManager` — ветка изоляции комнат: процесс и контейнер (030 §4.2–4.3; ТЗ 1.14 §1 п.10–15; записка
`design_process_rooms.md` §4, §8).

Держит планы заказов (что отправить ребёнку), живые удалённые комнаты (процесс, канал, исход), жнецов сносимых детей
и одну внутреннюю подписку на события добавления сообщения — перекачку вниз: добавленное в ленту удалённой комнаты
у родителя (кроме положенного самой перекачкой) уходит ребёнку. Ни реестра активностей, ни тела-ждуна локальной
комнаты здесь нет: они у менеджеров активностей и тулов."""
import dataclasses

from kernel import system_acts
from kernel.activities import MESSAGE_ADDED_EVENTS, MESSAGE_CHANGED_EVENTS, added_messages, feed_changes
from kernel.activities.errors import ActivityParamsError, IsolationNotSupportedError
from kernel.atomic import atomic_operation
from kernel.channels.kinds import LaunchParams
from kernel.entities.activity import (ISOLATION_CONTAINER, ISOLATION_PROCESS, SHELL_ATTACHED, SHELL_CONNECTING,
                                      RemoteRoomActivity)
from kernel.events import FORM_SYNC
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.rooms.remote import RemoteRoom, remote_room_body_async
from kernel.subsystem import KernelSubsystem
from kernel.tasks import spawn_detached_kernel_task
from sync.base import deadline_sanity
from sync.collections_rw import ReadWriteDict

#: Перекачка вниз подписана на события «после» всех операций, кладущих сообщение в ленту (030 §4.2 шаг 7: «сообщения,
#: добавляемые в ленту комнаты-у-родителя»), — перечень один у менеджера активностей, из объявлений операций, пачка
#: в том числе (ТЗ 1.15ж, пакет 1.5). Прочие изменения ленты оболочки (правки, удаления, вставки, пачечные замены) —
#: вторым уровнем, объектом `FeedChange` (ТЗ 1.15и, пакет А; было — не зеркалились, ТЗ 1.14 §1 п.13).
ADD_EVENTS = MESSAGE_ADDED_EVENTS
CHANGE_EVENTS = MESSAGE_CHANGED_EVENTS
#: Сколько исходов вышедших детей помнить для диагностики (код выхода по комнате): последние 256.
FINISHED_MEMORY = 256


@dataclasses.dataclass(frozen=True, slots=True)
class RemotePlan:
    isolation: str
    launch: LaunchParams


class KernelRoomManager(KernelSubsystem):
    def __init__(self, kernel):
        super().__init__(kernel, 'rooms')
        self._plans = ReadWriteDict('rooms.plans')
        self._live = ReadWriteDict('rooms.live')
        self._reapers = ReadWriteDict('rooms.reapers')
        self._finished = ReadWriteDict('rooms.finished')
        self._subscriptions = ()

    @property
    def kernel(self):
        return self._kernel

    def _start(self):
        self._kernel.activities.attach_remote_rooms(self)      # вердикт 2.9: удалённую комнату оркеструют комнаты
        events = self._kernel.events
        self._subscriptions = (tuple(events.kernel_subscribe_atomic(name, self._on_added, FORM_SYNC)
                                     for name in ADD_EVENTS)
                               + tuple(events.kernel_subscribe_atomic(name, self._on_changed, FORM_SYNC)
                                       for name in CHANGE_EVENTS))

    def _shutdown(self):
        self._kernel.activities.attach_remote_rooms(None)      # комнат больше нет — оболочки строить некому

    async def _shutdown_async(self):
        for room in self._live.values_snapshot():
            self.reap(room)
        # Дедлайн жнеца — два шага по `transport_kill_timeout` (вежливо и после убийства) плюс закрытие: ждать дольше
        # нечего, жнец сам добивает группу процесса.
        in_time = deadline_sanity(3 * self._kernel.settings.transport_kill_timeout, system_acts.monotonic)
        for handle in self._reapers.values_snapshot():
            try:
                await handle.result_async(in_time)
            except Exception as error:                   # жнец не должен сорвать остановку — громко
                self._notify(SEVERITY_WARNING, 'rooms.reaper_failed', f'жнец процесса комнаты: {error!r}')

    # --- режимы ---

    def check_isolation_available(self, isolation):
        """Умеет ли среда режим (ТЗ 1.14 §1 п.10): нет — `IsolationNotSupportedError` до любой мутации, без перехода к
        другому режиму (разрешённый, но недоступный режим — ошибка, а не подмена)."""
        kernel = self._kernel
        if isolation == ISOLATION_PROCESS:
            if kernel.launch_configuration is None:
                raise IsolationNotSupportedError('комната в режиме «process»: процесс собран без конфигурации запуска '
                                                 '(ядро встроено или собрано без точки входа) — родить ребёнка нечем')
            return
        if isolation == ISOLATION_CONTAINER:
            if not kernel.settings.container_enabled:
                raise IsolationNotSupportedError('комната в режиме «container»: контейнерная изоляция выключена '
                                                 '(настройка container_enabled) до решения докер-обвязки')
            if kernel.launch_configuration is None:
                raise IsolationNotSupportedError('комната в режиме «container»: процесс собран без конфигурации '
                                                 'запуска — нечем собрать argv ребёнка')
            return
        raise IsolationNotSupportedError(f'режим изоляции «{isolation}» неизвестен подсистеме комнат')

    # --- план и тело ---

    @staticmethod
    def check_launch_params(launch_params):
        """Заказ комнаты от родителя — `LaunchParams` вида каналов (шов менеджера активностей: тип заказа знают
        комнаты, не активности)."""
        if not isinstance(launch_params, LaunchParams):
            raise ActivityParamsError(f'заказ комнаты — LaunchParams, получено {type(launch_params).__name__}')

    def plan_remote_room(self, room, request, meta, snapshot=None):
        """Заказ ребёнку — из атомарной операции создания комнаты, сразу после регистрации и до события «комната
        создана»: план и очередь вниз заводятся здесь, поэтому всё, что добавят в ленту комнаты до старта её тела (в том
        числе обработчики этого события), встаёт в очередь и уходит ребёнку после заказа, в порядке ленты. `snapshot`
        — снимок при старте (`ApplySnapshot`): комната из снимка в процессе и воскрешение оболочки из линии ребёнка
        (ТЗ 1.15 §1 п.35, записка §9.4); с ним `request` вправе быть пустым."""
        plan = RemotePlan(room.isolation, LaunchParams(room.id, room.root_id, request, meta, snapshot))
        self._plans.set(room.id, RemoteRoom(self, room.id, plan))

    def planned_launch(self, room_id):
        """Заказ ребёнку комнаты — ещё в плане или уже у живой удалённой комнаты; `None` — комнаты у подсистемы нет
        (оболочка с телом-обрывом, локальная комната, вышедший ребёнок)."""
        found, room = self._plans.try_get(room_id)
        if not found:
            found, room = self._live.try_get(room_id)
        return room.plan.launch if found else None

    async def remote_room_body_async(self, room_id):
        """Тело записи исполнения удалённой комнаты (менеджер тулов зовёт его как тело комнатного тула)."""
        return await remote_room_body_async(self, room_id)

    def on_room_deleted(self, room):
        """Шов менеджера активностей (под его операцией удаления): оболочка снята с реестра — план заказа, чьё тело так
        и не стартовало (снос или замещение мира до первой строки тела), забывается; живую комнату добивает жнец
        через запись исполнения."""
        self._plans.try_remove(room.id)

    def begin(self, room_id):
        found, room = self._plans.try_get(room_id)
        if not found:
            raise RuntimeError(f'комната {room_id.value}: плана заказа нет — тело удалённой комнаты без создания')
        # Сначала в живые, потом из плана; перекачка читает в обратном порядке (план, потом живые): записи идут под
        # замками словарей, и «нет в плане» означает «в живых уже есть» — окна потери между двумя чтениями нет (CH-04).
        self._live.set(room_id, room)
        self._plans.try_remove(room_id)
        self._mark_connecting_atomic(room_id)
        return room

    # --- состояния оболочки (ТЗ 1.15 §1 п.28): переходы — атомарные операции под KernelLock ---

    def _shell(self, room_id):
        room = self._kernel.activities.kernel_find_activity_atomic(room_id)
        return room if isinstance(room, RemoteRoomActivity) else None

    @atomic_operation('rooms.connecting')
    def _mark_connecting_atomic(self, room_id):
        """Тело стартовало: процесс запускается, канала ещё нет — оболочка «соединяется с телом»."""
        if self._shell(room_id) is not None:
            self._kernel.activities.kernel_set_room_shell_state_atomic(room_id, SHELL_CONNECTING)

    def world_channel_attached(self, channel):
        """Шов менеджера каналов (под его атомарной операцией): канал мира присоединён — оболочка комнаты `source`
        «тело подключено»; каналы с иным источником (тесты, встраивание) оболочки не имеют."""
        shell = self._shell_of(channel)
        if shell is not None:
            self._kernel.activities.kernel_set_room_shell_state_atomic(shell.id, SHELL_ATTACHED)

    def world_channel_detached(self, channel):
        """Шов менеджера каналов: канал исключён из коллекции — оболочка, если ещё жива, снова «соединяется»
        (тело ещё не вышло; снос комнаты снимает запись сам)."""
        shell = self._shell_of(channel)
        if shell is not None:
            self._kernel.activities.kernel_set_room_shell_state_atomic(shell.id, SHELL_CONNECTING)

    def _shell_of(self, channel):
        """Оболочка комнаты канала по его `room_id`; канал без комнаты (вверх, тестовый) — `None`."""
        return None if channel.room_id is None else self._shell(channel.room_id)

    def _detach(self, room):
        if room.channel is not None:
            channel = self._kernel.channels.kernel_detach_world_channel_atomic(room.channel.name)
            if channel is not None:
                channel.close()

    def finish(self, room):
        self._live.try_remove(room.room_id)
        self._remember(room)
        self._detach(room)

    def reap(self, room):
        """Отделённый жнец: снос снаружи, остановка системы, крах тела — процесс уходит, не оставаясь зомби."""
        self._live.try_remove(room.room_id)
        if self._reapers.contains(room.room_id):
            return
        loop = self._kernel.event_loop
        if loop is None:
            # Живой комнаты без цикла событий не бывает (тело — задача цикла); если всё же так — процесс убивается
            # сразу и громко, а не остаётся сиротой за молчаливым возвратом (CH-12).
            self._notify(SEVERITY_ERROR, 'rooms.reaper_without_loop',
                         f'комната {room.room_id.value}: жнецу негде работать — цикла событий нет; процесс убит сразу')
            if room.child is not None:
                room.child.kill_non_atomic(tree=True)
            self._remember(room)
            self._detach(room)
            return

        def done(handle):
            self._reapers.try_remove(room.room_id)
            self._remember(room)
            self._detach(room)
        handle = spawn_detached_kernel_task(room.reap_async, name=f'rooms.reaper:{room.room_id.value}', loop=loop,
                                            on_done=done, kernel=self._kernel)
        self._reapers.set(room.room_id, handle)

    def _remember(self, room):
        self._finished.set(room.room_id, room.exit_code)
        while self._finished.size() > FINISHED_MEMORY:
            oldest = self._finished.keys_snapshot()[0]
            self._finished.try_remove(oldest)

    # --- перекачка вниз ---

    def _on_added(self, payload):
        """Синхронный обработчик под замком: одиночное добавление и пачка — одинаково, в порядке операции."""
        for activity_id, message in added_messages(payload):
            room = self.remote_room_of(activity_id)
            if room is not None:
                room.offer_down(message)
        return None

    def _on_changed(self, payload):
        """Синхронный обработчик под замком: изменения ленты оболочки — вниз вторым уровнем, в порядке операции."""
        for activity_id, change in feed_changes(payload):
            room = self.remote_room_of(activity_id)
            if room is not None:
                room.offer_change(change)
        return None

    def remote_room_of(self, room_id):
        """Удалённая комната — ещё в плане (тело не стартовало, очередь вниз уже есть) или живая; `None` — нет.
        Порядок чтения «план, потом живые» — обратный порядку записи `begin` (CH-04)."""
        found, room = self._plans.try_get(room_id)
        if not found:
            found, room = self._live.try_get(room_id)
        return room if found else None

    # --- диагностика (стенд) ---

    def child_pids(self):
        """Живые дочерние миры: `((id комнаты, pid процесса), …)` — перечень процессов режима «дочерние миры»
        (ТЗ 1.15 §1 п.10); комната без процесса ещё (план) или уже (финал) — не в перечне."""
        out = []
        for room_id, room in self._live.snapshot():
            child = room.child
            if child is not None and child.pid is not None and not child.is_closed:
                out.append((room_id, child.pid))
        return tuple(out)

    def child_process_of(self, room_id):
        found, room = self._live.try_get(room_id)
        return room.child if found else None

    def channel_of(self, room_id):
        found, room = self._live.try_get(room_id)
        return room.channel if found else None

    def exit_code_of(self, room_id):
        """Код выхода процесса комнаты, когда он известен; `None` — ещё жив или неизвестна такая комната."""
        found, code = self._finished.try_get(room_id)
        return code if found else None

    def reapers_pending(self):
        return self._reapers.size()

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update(live=self._live.size(), reapers=self._reapers.size(), plans=self._plans.size())
        return snapshot
