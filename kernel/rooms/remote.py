# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тело удалённой комнаты (030 §4.2 шаги 2–7 и три пути завершения; записка `design_process_rooms.md` §4.3).

Ядерный код, действующий от имени ядра (процесс и канал мира принадлежат ядру), под кадром тела комнатного тула:
запуск системы самой собой → канал мира над пайпами ребёнка → объект `launch_params` (и слепок глобальных
контейнеру) → перекачка: вверх — сообщения ребёнка в ленту-зеркало операцией «добавить, если нет» под флагом
перекачки, изменения ленты ребёнка (второй уровень, `FeedChange`; ТЗ 1.15и) — дверью применения к зеркалу; вниз —
добавления в ленту комнаты у родителя и её изменения (кроме положенных самой перекачкой) отправителем-задачей ядра: очередь
записи канала полна — обратное давление (сообщение ждёт в голове очереди вниз, порядок цел); очередь вниз растёт —
по ½ и ¾ потолка `room_outbox_messages` WARNING «комната отстаёт», сверх потолка — канал закрыт с причиной
`backlog_overflow` и комната умирает крахом (вердикт 6.3 ТЗ 1.15ж); ошибка укладки одного сообщения — ERROR с его
идентификатором, перекачка живёт; закрытый канал — штатный выход отправителя →
завершение:
- конец потока и код выхода 0 — штатно, тело возвращает `None`: последним сообщением ленты остаётся ответ корневой;
- иной код или смерть — `RemoteRoomCrashError` с кодом выхода и хвостом stderr (штатная смерть тула с ошибкой);
- отмена (снос комнаты, остановка системы) — жнец: `finish` → выход не дольше `transport_kill_timeout` → убить группу.
"""
import dataclasses

from kernel.action_context import acting_as_kernel_scope
from kernel.acts import names as act_names
from kernel.acts.scope import unrestricted_acts_scope
from kernel.channels.endpoint import ActEndpoint
from kernel.channels.kinds import Finish
from kernel.channels.projection import OVERFLOW_CLOSE_CHANNEL, FeedProjection, OutboxPolicy, ProjectionReports
from kernel.entities.activity import ISOLATION_CONTAINER
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from kernel.rooms.errors import RemoteRoomCrashError
from kernel.rooms.launch import kernel_spawn_self_process_async
from kernel.tasks import spawn_kernel_task
from kernel.transport import CLOSE_EOF
from kernel.snapshots.delivery import prepare_bodies_for_container_async

#: Причина закрытия канала мира, когда очередь вниз переросла потолок: ребёнок не читает, копить дальше нельзя.
CLOSE_BACKLOG_OVERFLOW = 'backlog_overflow'
#: Доли потолка очереди вниз, на переходе через которые — предупреждение о замедлении (вердикт 6.3).
BACKLOG_WARNING_SHARES = (1 / 2, 3 / 4)


class RemoteRoom:
    """Живая удалённая комната у родителя: процесс, канал мира, очередь вниз, исход."""

    def __init__(self, manager, room_id, plan):
        self.manager = manager
        self.room_id = room_id
        self.plan = plan
        self.child = None
        self.exit_code = None
        self.container_name = None             # контейнерная комната — имя контейнера у демона (id комнаты)
        # Перекачка — проекция ленты комнаты на канал мира (ТЗ 1.15ж, пакет 4.12; вердикт 2.2): очередь вниз копится с
        # плана комнаты, канал присоединяется в `run_async`; анти-эхо, обратное давление, потолок — у проекции.
        settings = manager.kernel.settings
        self.projection = FeedProjection(
            f'room:{room_id.value}',
            policy=OutboxPolicy(settings.room_outbox_messages, OVERFLOW_CLOSE_CHANNEL,
                                lagging_shares=BACKLOG_WARNING_SHARES, close_reason=CLOSE_BACKLOG_OVERFLOW),
            reports=ProjectionReports(overflow=self._backlog_overflowed, not_sent=self._message_not_sent,
                                      lagging=self._backlog_lagging),
            alive=manager.kernel.is_alive, quantum=settings.transport_wait_quantum, deliver=self._pump_up,
            deliver_change=self._pump_change_up)

    @property
    def channel(self):
        """Канал мира комнаты — канал её проекции (`None` до открытия в `run_async`)."""
        return self.projection.channel

    @channel.setter
    def channel(self, channel):
        self.projection.attach(channel)

    # --- вниз: от синхронного обработчика добавления к отправителю ---

    def offer_down(self, message):
        """Из синхронного обработчика «сообщение добавлено» (под замком): только постановка, отправка — задачей."""
        self.projection.offer(message)

    def offer_change(self, change):
        """Из синхронного обработчика изменения ленты (под замком): второй уровень — в ту же очередь вниз."""
        self.projection.offer_change(change)

    def _backlog_lagging(self, size, limit):
        self.manager._notify(SEVERITY_WARNING, 'rooms.backlog',
                             f'комната {self.room_id.value} отстаёт: очередь вниз {size} из {limit}')

    def _backlog_overflowed(self, limit, _evicted):
        self.manager._notify(SEVERITY_ERROR, 'rooms.backlog_overflow',
                             f'комната {self.room_id.value}: очередь вниз переросла потолок {limit} — ребёнок не '
                             f'читает; канал закрывается, комната умирает')

    def _message_not_sent(self, message, error):
        self.manager._notify(SEVERITY_ERROR, 'rooms.message_not_sent',
                             f'комната {self.room_id.value}: сообщение {message.id.value} не уложилось — '
                             f'{type(error).__name__}: {error}; перекачка продолжается')

    def outbox_snapshot(self):
        """Очередь вниз на момент (диагностика и тесты)."""
        return self.projection.outbox_snapshot()

    def start_sender(self):
        """Отправитель вниз — писатель проекции задачей ядра с докладом о падении (дверь `kernel/tasks.py`)."""
        kernel = self.manager.kernel
        return spawn_kernel_task(self.projection.writer_async, name=f'room:{self.room_id.value}.sender',
                                 loop=kernel.event_loop, kernel=kernel)

    # --- вверх ---

    def _pump_up(self, message):
        """Сообщение ребёнка — в ленту-зеркало «добавить, если нет» (под флагом проекции: вниз не вернётся)."""
        activities = self.manager.kernel.activities
        if activities.kernel_activity_exists_atomic(self.room_id):
            activities.kernel_add_message_if_absent_atomic(self.room_id, message)

    def _pump_change_up(self, change):
        """Изменение ленты ребёнка — в ленту-зеркало дверью применения (под флагом проекции: вниз не вернётся)."""
        activities = self.manager.kernel.activities
        if activities.kernel_activity_exists_atomic(self.room_id):
            activities.kernel_apply_feed_change_atomic(self.room_id, change)

    # --- жизнь ---

    async def run_async(self):
        kernel = self.manager.kernel
        name = f'room:{self.room_id.value}'
        in_container = self.plan.isolation == ISOLATION_CONTAINER
        # Имя контейнера — id комнаты: по нему жнец останавливает контейнер у демона (ТЗ 1.15ж, пакет 6.12).
        self.container_name = self.room_id.value if in_container else None
        self.child = await kernel_spawn_self_process_async(kernel, name=name, in_container=in_container,
                                                           container_name=self.container_name)
        stdin, stdout = self.child.stdio_talons
        endpoint = ActEndpoint(kernel, read_talon=stdout, write_talon=stdin,
                               chunk_size=kernel.settings.transport_read_chunk_bytes, owns_talons=False, name=name)
        self.channel = kernel.channels.kernel_open_world_channel_non_atomic(name, endpoint, source=self.room_id.value,
                                                                        room_id=self.room_id,
                                                                        same_machine=not in_container)
        launch = self.plan.launch
        if in_container and launch.snapshot is not None:
            # Тела снимка контейнеру — по настройке (ТЗ 1.15 §1 п.36); отказ — крах тела до заказа, ребёнок без
            # корневой выйдет сам по таймауту заказа.
            launch = dataclasses.replace(launch, snapshot=await prepare_bodies_for_container_async(kernel, launch.snapshot))
        data, _holds = await self.channel.protocol.encode_object_async(launch)
        self.channel.enqueue_service(data)
        if in_container:
            # Слепок глобальных — одной атомарной операцией сразу за заказом: пары и постановка под замком, волна о
            # записи между присоединением и слепком не обгоняет его (ТЗ 1.15ж, пакет 1.17).
            kernel.channels.kernel_send_globals_snapshot_atomic(self.channel)
        sender = self.start_sender()
        try:
            await self.projection.reader_async()     # до конца потока ребёнка: принятое до него — в ленте
        finally:
            sender.cancel()
        code = await self.child.terminate_async(kernel.settings.transport_kill_timeout)
        await self.child.wait_stderr_async(kernel.settings.transport_kill_timeout)
        self.exit_code = code
        if code != 0:
            raise RemoteRoomCrashError(self._crash_text(code))
        return None

    def _crash_text(self, code):
        tail = self.child.stderr_tail.decode('utf-8', 'replace').strip()
        reason = self.channel.close_reason if self.channel is not None else None
        text = f'процесс комнаты завершился не штатно: код выхода {code}'
        if self.projection.overflowed:
            text += (f' (очередь вниз переполнена: ребёнок не читал, потолок '
                     f'{self.manager.kernel.settings.room_outbox_messages})')
        elif reason not in (None, CLOSE_EOF):
            text += f' (канал: {reason})'
        return text + (f'; хвост stderr:\n{tail}' if tail else '; stderr пуст')

    async def _stop_container_async(self):
        """Контейнерная комната — `proc.container.kill` по её имени; не контейнер — ничего. Код выхода команды не ноль
        (контейнер уже остановлен или его нет) — INFO, не ошибка: жнец доводит снос до конца."""
        name = self.container_name
        if name is None:
            return
        kernel = self.manager.kernel
        act = kernel.acts.kernel_get_act_atomic(act_names.PROC_CONTAINER_KILL_ACT_NAME)
        code = (await act.run_async(kernel.settings.container_runtime, name)).value
        if code != 0:
            self.manager._notify(SEVERITY_INFO, 'rooms.container_kill_nonzero',
                                   f'контейнер «{name}»: «{kernel.settings.container_runtime} kill» вернул {code} '
                                   f'(уже остановлен или его нет)')

    async def reap_async(self):
        """Жнец (снос снаружи и остановка системы): `finish` → выход не дольше дедлайна → убить группу → закрыть."""
        kernel = self.manager.kernel
        timeout = kernel.settings.transport_kill_timeout
        channel, child = self.channel, self.child
        finish_sent = False
        if channel is not None and not channel.is_closed:
            data, _holds = channel.protocol.encode_object(Finish('снос комнаты у родителя'))
            finish_sent = channel.enqueue_service(data)
        if child is not None:
            # `finish` не ушёл (канал закрыт) — вежливого выхода не будет: сразу убить, дедлайн не ждать (CH-14).
            if not finish_sent:
                await self._stop_container_async()
                await child.kill_async(tree=True)
            if self.container_name is None:
                code = await child.terminate_async(timeout)
            else:
                code = await child.wait_async(timeout)
                if code is None:
                    # Дедлайн вышел: контейнер останавливается у демона актом (клиента `docker run` убить мало — его
                    # группа контейнер не держит), затем добивается клиент (ТЗ 1.15ж, пакет 6.12; арх 030 §4.3).
                    await self._stop_container_async()
                    code = await child.terminate_async(timeout)
            self.exit_code = code
            await child.close_async(kill_timeout=timeout, kill_tree=True)
        if channel is not None:
            channel.close()


async def remote_room_body_async(manager, room_id):
    """Тело удалённой комнаты под кадром тела комнатного тула; действует от имени ядра."""
    room = manager.begin(room_id)
    with acting_as_kernel_scope('rooms.remote_body'), unrestricted_acts_scope():
        try:
            result = await room.run_async()
        except BaseException:                        # отмена (снос, остановка) и крах — одинаково: жнец, ошибка наверх
            manager.reap(room)
            raise
        manager.finish(room)
        if room.child is not None:
            await room.child.close_async(kill_timeout=manager.kernel.settings.transport_kill_timeout, kill_tree=True)
        if room.channel is not None:
            room.channel.close()
        return result
