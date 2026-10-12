# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тело удалённой комнаты (030 §4.2 шаги 2–7 и три пути завершения; записка `design_process_rooms.md` §4.3).

Ядерный код, действующий от имени ядра (процесс и канал мира принадлежат ядру), под кадром тела комнатного тула:
запуск системы самой собой → канал мира над пайпами ребёнка → объект `launch_params` (и слепок глобальных
контейнеру) → перекачка: вверх — сообщения ребёнка в ленту-зеркало операцией «добавить, если нет» под флагом
перекачки; вниз — добавления в ленту комнаты у родителя (кроме положенных самой перекачкой) отправителем-задачей →
завершение:
- конец потока и код выхода 0 — штатно, тело возвращает `None`: последним сообщением ленты остаётся ответ корневой;
- иной код или смерть — `RemoteRoomCrashError` с кодом выхода и хвостом stderr (штатная смерть тула с ошибкой);
- отмена (снос комнаты, остановка системы) — жнец: `finish` → выход не дольше `transport_kill_timeout` → убить группу.
"""
import asyncio
import contextvars
import dataclasses

from kernel import system_acts
from kernel.action_context import acting_as_kernel_scope
from kernel.acts.scope import unrestricted_acts_scope
from kernel.channels.endpoint import ActEndpoint
from kernel.channels.kinds import Finish, GlobalsSnapshot
from kernel.entities.activity import ISOLATION_CONTAINER
from kernel.rooms.errors import RemoteRoomCrashError
from kernel.rooms.launch import kernel_spawn_self_process_async
from kernel.transport import TransportClosedError, TransportProtocolError
from sync.async_floor import AsyncAutoResetEvent
from sync.collections_concurrent import ConcurrentQueue
from sync.errors import WaitExhaustedError

#: Флаг перекачки: сообщение кладёт в ленту-зеркало сама перекачка — обратно в канал его не отправлять (анти-эхо по
#: построению, записка §4.3 п.4).
PUMPING = contextvars.ContextVar('rooms_pumping', default=None)


class RemoteRoom:
    """Живая удалённая комната у родителя: процесс, канал мира, очередь вниз, исход."""

    def __init__(self, manager, room_id, plan):
        self.manager = manager
        self.room_id = room_id
        self.plan = plan
        self.child = None
        self.channel = None
        self.exit_code = None
        self._outbox = ConcurrentQueue(f'rooms.{room_id.value}.outbox')
        self._outbox_signal = AsyncAutoResetEvent(f'rooms.{room_id.value}.outbox')

    # --- вниз: от синхронного обработчика добавления к отправителю ---

    def offer_down(self, message):
        """Из синхронного обработчика «сообщение добавлено» (под замком): только постановка, отправка — задачей."""
        if PUMPING.get() == self.room_id:
            return
        self._outbox.enqueue(message)
        loop = self.manager.kernel.event_loop
        if loop is not None:
            self._outbox_signal.set_from_thread(loop)

    async def _sender(self):
        channel = self.channel
        while not channel.is_closed:
            found, message = self._outbox.try_dequeue()
            if not found:
                try:
                    await self._outbox_signal.wait(lambda: not channel.is_closed and self._outbox.size() == 0,
                                                   channel._quantum)
                except WaitExhaustedError:
                    pass
                continue
            await channel.send_message_async(message)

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
        handles = self.child._handles
        endpoint = ActEndpoint(kernel, read_talon=handles.stdout, write_talon=handles.stdin,
                               chunk_size=kernel.settings.transport_read_chunk_bytes, owns_talons=False, name=name)
        self.channel = kernel.channels.kernel_attach_world_channel_atomic(name, endpoint, source=self.room_id.value,
                                                                        same_machine=not in_container)
        launch = self.plan.launch
        if in_container and launch.snapshot is not None:
            # Тела снимка контейнеру — по настройке (ТЗ 1.15 §1 п.36); отказ — крах тела до заказа, ребёнок без
            # корневой выйдет сам по таймауту заказа.
            from kernel.snapshots.delivery import prepare_bodies_for_container_async
            launch = dataclasses.replace(launch, snapshot=await prepare_bodies_for_container_async(kernel, launch.snapshot))
        data, _holds = await self.channel.protocol.encode_object_async(launch)
        self.channel.enqueue_service(data)
        if in_container:
            pairs = kernel.globals.kernel_global_get_pairs_atomic()
            data, _holds = await self.channel.protocol.encode_object_async(GlobalsSnapshot(tuple(pairs)))
            self.channel.enqueue_service(data)
        from sync.tasks import spawn_task
        sender = spawn_task(self._sender, name=f'{name}.sender')
        try:
            await self._receiver()                   # до конца потока ребёнка: принятое до него — в ленте
        finally:
            sender.cancel()
        code = await self.child.wait_async(kernel.settings.transport_kill_timeout)
        await self.child.wait_stderr_async(kernel.settings.transport_kill_timeout)
        if code is None:
            await self.child.kill_async(tree=True)
            code = await self.child.wait_async(kernel.settings.transport_kill_timeout)
        self.exit_code = code
        if code != 0:
            raise RemoteRoomCrashError(self._crash_text(code))
        return None

    def _crash_text(self, code):
        tail = self.child.stderr_tail.decode('utf-8', 'replace').strip()
        reason = self.channel.close_reason if self.channel is not None else None
        text = f'процесс комнаты завершился не штатно: код выхода {code}'
        if reason not in (None, 'eof'):
            text += f' (канал: {reason})'
        return text + (f'; хвост stderr:\n{tail}' if tail else '; stderr пуст')

    async def reap_async(self):
        """Жнец (снос снаружи и остановка системы): `finish` → выход не дольше дедлайна → убить группу → закрыть."""
        kernel = self.manager.kernel
        timeout = kernel.settings.transport_kill_timeout
        channel, child = self.channel, self.child
        if channel is not None and not channel.is_closed:
            try:
                data, _holds = channel.protocol.encode_object(Finish('снос комнаты у родителя'))
                channel.enqueue_service(data)
            except TransportClosedError:
                pass
        if child is not None:
            code = await child.wait_async(timeout)
            if code is None:
                await child.kill_async(tree=True)
                code = await child.wait_async(timeout)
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
        except asyncio.CancelledError:
            manager.reap(room)
            raise
        except BaseException:
            manager.reap(room)
            raise
        manager.finish(room)
        if room.child is not None:
            await room.child.close_async(kill_timeout=manager.kernel.settings.transport_kill_timeout, kill_tree=True)
        if room.channel is not None:
            room.channel.close()
        return result
