# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тело удалённой комнаты (030 §4.2 шаги 2–7 и три пути завершения; записка `design_process_rooms.md` §4.3).

Ядерный код, действующий от имени ядра (процесс и канал мира принадлежат ядру), под кадром тела комнатного тула:
запуск системы самой собой → канал мира над пайпами ребёнка → объект `launch_params` (и слепок глобальных
контейнеру) → перекачка: вверх — сообщения ребёнка в ленту-зеркало операцией «добавить, если нет» под флагом
перекачки; вниз — добавления в ленту комнаты у родителя (кроме положенных самой перекачкой) отправителем-задачей ядра: очередь
записи канала полна — обратное давление (сообщение ждёт в голове очереди вниз, порядок цел); очередь вниз растёт —
по ½ и ¾ потолка `room_outbox_messages` WARNING «комната отстаёт», сверх потолка — канал закрыт с причиной
`backlog_overflow` и комната умирает крахом (вердикт 6.3 ТЗ 1.15ж); ошибка укладки одного сообщения — ERROR с его
идентификатором, перекачка живёт; закрытый канал — штатный выход отправителя →
завершение:
- конец потока и код выхода 0 — штатно, тело возвращает `None`: последним сообщением ленты остаётся ответ корневой;
- иной код или смерть — `RemoteRoomCrashError` с кодом выхода и хвостом stderr (штатная смерть тула с ошибкой);
- отмена (снос комнаты, остановка системы) — жнец: `finish` → выход не дольше `transport_kill_timeout` → убить группу.
"""
import contextvars
import dataclasses

from kernel import system_acts
from kernel.action_context import acting_as_kernel_scope
from kernel.acts.scope import unrestricted_acts_scope
from kernel.blocks.errors import BlockError
from kernel.channels.endpoint import ActEndpoint
from kernel.channels.errors import ChannelOverflowError
from kernel.channels.kinds import Finish
from kernel.entities.activity import ISOLATION_CONTAINER
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.rooms.errors import RemoteRoomCrashError
from kernel.rooms.launch import kernel_spawn_self_process_async
from kernel.serialization.errors import SerializationError
from kernel.serialization.structural import StructureError
from kernel.tasks import spawn_kernel_task
from kernel.transport import CLOSE_EOF, TransportClosedError, TransportProtocolError
from sync.errors import WaitExhaustedError
from sync.mailbox import Mailbox
from kernel.snapshots.delivery import prepare_bodies_for_container_async

#: Флаг перекачки: сообщение кладёт в ленту-зеркало сама перекачка — обратно в канал его не отправлять (анти-эхо по
#: построению, записка §4.3 п.4).
PUMPING = contextvars.ContextVar('rooms_pumping', default=None)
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
        self.channel = None
        self.exit_code = None
        # Очередь вниз: кладёт синхронный обработчик под замком ядра (любой поток), разбирает отправитель — ящик слоя
        # (ТЗ 1.15ж, пакет 4.11: X-24); цикл отправителя ящик приклеивает при первом ожидании.
        self._outbox = Mailbox(f'rooms.{room_id.value}.outbox')
        self._backlog_warned = 0          # сколько долей потолка уже отмечено предупреждением (не повторять)
        self._backlog_overflow = False

    # --- вниз: от синхронного обработчика добавления к отправителю ---

    def offer_down(self, message):
        """Из синхронного обработчика «сообщение добавлено» (под замком): только постановка, отправка — задачей."""
        if PUMPING.get() == self.room_id:
            return
        self._outbox.post(message)
        self._account_backlog(self._outbox.size())

    def _account_backlog(self, size):
        """Очередь вниз против потолка — на каждом добавлении (все добавления — атомарные операции под замком ядра,
        счётчики не гонятся): переход через долю потолка — WARNING один раз; сверх потолка — ERROR и признак, по
        которому отправитель закрывает канал с причиной (комната умрёт крахом с ней). Точка перехода видна точно —
        отправитель мог бы увидеть очередь уже далеко за ней."""
        limit = self.manager.kernel.settings.room_outbox_messages
        while (self._backlog_warned < len(BACKLOG_WARNING_SHARES)
               and size >= limit * BACKLOG_WARNING_SHARES[self._backlog_warned]):
            self._backlog_warned += 1
            self.manager._notify(SEVERITY_WARNING, 'rooms.backlog',
                                 f'комната {self.room_id.value} отстаёт: очередь вниз {size} из {limit}')
        if size > limit and not self._backlog_overflow:
            self._backlog_overflow = True
            self.manager._notify(SEVERITY_ERROR, 'rooms.backlog_overflow',
                                 f'комната {self.room_id.value}: очередь вниз {size} переросла потолок {limit} — '
                                 f'ребёнок не читает; канал закрывается, комната умирает')

    def outbox_snapshot(self):
        """Очередь вниз на момент (диагностика и тесты)."""
        return self._outbox.snapshot()

    def start_sender(self):
        """Отправитель вниз — задача ядра с докладом о падении (дверь `kernel/tasks.py`): падение не молчит."""
        kernel = self.manager.kernel
        return spawn_kernel_task(self._sender, name=f'room:{self.room_id.value}.sender', loop=kernel.event_loop,
                                 kernel=kernel)

    async def _sender(self):
        channel = self.channel
        kernel = self.manager.kernel
        quantum = kernel.settings.transport_wait_quantum
        pending = None                    # сообщение в голове очереди, не принятое каналом: ждёт места, порядок цел
        while not channel.is_closed:
            if self._backlog_overflow:
                channel.close(CLOSE_BACKLOG_OVERFLOW)                 # закрытие — вне замка, в задаче
                return
            if pending is None:
                found, pending = self._outbox.try_take()
                if not found:
                    try:
                        await self._outbox.wait_async(
                            lambda box: box.size() > 0 or channel.is_closed or self._backlog_overflow,
                            kernel.is_alive, quantum)
                    except WaitExhaustedError:
                        pass                                          # ядро умерло: круг увидит закрытый канал
                    continue
            try:
                await channel.send_message_async(pending)
            except ChannelOverflowError:
                # Очередь записи канала полна — обратное давление: квант (посылки вниз ждущего не будят — предикат
                # смотрит только на закрытие канала).
                try:
                    await self._outbox.wait_async(lambda box: channel.is_closed, kernel.is_alive, quantum)
                except WaitExhaustedError:
                    pass                                              # ядро умерло: круг увидит закрытый канал
                continue
            except TransportClosedError:
                return                                                # канал закрылся — штатный выход
            except (SerializationError, StructureError, BlockError, OSError) as error:
                self.manager._notify(SEVERITY_ERROR, 'rooms.message_not_sent',
                                     f'комната {self.room_id.value}: сообщение {pending.id.value} не уложилось — '
                                     f'{type(error).__name__}: {error}; перекачка продолжается')
            pending = None

    # --- вверх ---

    async def _receiver(self):
        activities = self.manager.kernel.activities
        while True:
            try:
                message = await self.channel.pop_message_async()
            except (TransportClosedError, TransportProtocolError):
                return
            token = PUMPING.set(self.room_id)
            try:
                if activities.kernel_activity_exists_atomic(self.room_id):
                    activities.kernel_add_message_if_absent_atomic(self.room_id, message)
            finally:
                PUMPING.reset(token)

    # --- жизнь ---

    async def run_async(self):
        kernel = self.manager.kernel
        name = f'room:{self.room_id.value}'
        in_container = self.plan.isolation == ISOLATION_CONTAINER
        self.child = await kernel_spawn_self_process_async(kernel, name=name, in_container=in_container)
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
            await self._receiver()                   # до конца потока ребёнка: принятое до него — в ленте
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
        if self._backlog_overflow:
            text += (f' (очередь вниз переполнена: ребёнок не читал, потолок '
                     f'{self.manager.kernel.settings.room_outbox_messages})')
        elif reason not in (None, CLOSE_EOF):
            text += f' (канал: {reason})'
        return text + (f'; хвост stderr:\n{tail}' if tail else '; stderr пуст')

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
                await child.kill_async(tree=True)
            code = await child.terminate_async(timeout)
            self.exit_code = code
            await child.close_async(kill_timeout=timeout, kill_tree=True)
        if channel is not None:
            channel.close()


async def remote_room_body_async(manager, room_id):
    """Тело удалённой комнаты под кадром тела комнатного тула; действует от имени ядра."""
    room = manager.begin(room_id)
    with acting_as_kernel_scope(), unrestricted_acts_scope():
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
