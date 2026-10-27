# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 1.5 (CH-03, CH-04, CH-08, CH-12, CH-14, CH-15; B-02, N-02): перекачка вниз у родителя.
Отправитель — задача ядра с докладом: переполнение очереди записи канала — обратное давление, не падение; очередь
вниз — с потолком, за которым комната умирает с причиной и предупреждениями о замедлении до того (вердикт 6.3);
закрытие канала — штатный выход; ошибка укладки одного сообщения — ERROR и перекачка живёт. Пачка сообщений
(`kernel_add_multi_messages_atomic`) уходит ребёнку по порядку; перечень событий добавления — один у ядра, из
объявлений операций. Поток под замком добавляет, цикл зовёт `begin` — ни одной потери. Жнец: канал закрыт при живом
ребёнке — убийство сразу; без цикла событий — ERROR и синхронное убийство."""
import asyncio

from kernel.activities import ACTIVITY_DELETED_EVENT, MESSAGE_ADDED_EVENTS, added_messages
from kernel.activities.model import FEED_EDITED, FeedChange, MessageChangePayload, MessagePayload, MessagesPayload
from kernel.entities.message import Message
from kernel.entities.activity import ToolLaunchParams
from kernel.launch_config import LaunchConfiguration
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.rooms.remote import CLOSE_BACKLOG_OVERFLOW, RemoteRoom
from sync.threads import spawn_thread
from tests.contract.kernel.process_rooms._support import (DEADLINE, ChannelsAsyncContractCase, ChannelsContractCase,
                                                          Peer, as_module, memory_endpoint_pair, text, wait_until,
                                                          wait_until_async)
from tests.contract.kernel.tools_manager._support import A


class _PumpMixin:
    def _parent(self, **overrides):
        kernel, _ = self.make_channels_kernel(launch=LaunchConfiguration.parse(['--root_room=channel']), **overrides)
        self.register(kernel, 'child_root', arguments=(A('x', optional=True),))
        return kernel

    def _planned_room(self, kernel):
        with as_module('tester'):
            return kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('child_root', ()), 'process')

    def _attach(self, kernel, room_id):
        """Тело «стартовало»: комната в живых, канал мира над парой в памяти — как в `run_async`, но без процесса."""
        room = kernel.rooms.begin(room_id)
        kernel_side, peer_side = memory_endpoint_pair(f'room-{room_id.value}')
        self.addCleanup(peer_side.close)
        room.channel = kernel.channels.kernel_open_world_channel_non_atomic(f'room:{room_id.value}', kernel_side,
                                                                         source=room_id.value, room_id=room_id)
        peer = Peer(kernel, peer_side)
        self.addCleanup(peer.close)
        return room, peer

    @staticmethod
    def _add(kernel, room_id, label):
        with as_module('tester'):
            return kernel.activities.kernel_add_message_atomic(room_id, text(label))

    @staticmethod
    def _texts(units):
        return [unit.value.chunks_non_atomic()[0].text for unit in units if Peer.is_message(unit)]


class BatchAndOrderTest(_PumpMixin, ChannelsContractCase):
    def test_a_batch_into_a_planned_room_lands_in_the_outbox_in_order_and_only_its_own_items(self):
        kernel = self._parent()
        room_id = self._planned_room(kernel)
        other = self._planned_room(kernel)
        first, second, foreign = text('пачка 1'), text('пачка 2'), text('чужое')
        with as_module('tester'):
            kernel.activities.kernel_add_multi_messages_atomic(((room_id, first), (other, foreign), (room_id, second)))
        room = kernel.rooms.remote_room_of(room_id)
        self.assertEqual([message.id for message in room.outbox_snapshot()], [first.id, second.id])
        self.assertEqual([message.id for message in kernel.rooms.remote_room_of(other).outbox_snapshot()], [foreign.id])

    def test_the_kernel_tuple_of_adding_events_covers_every_declared_adding_operation(self):
        from kernel.events.declared import declared_operation_events
        # Вставки в середину — не добавления: они едут вторым уровнем с якорем (ТЗ 1.15и; test_feed_changes.py).
        adding = {f'after_{operation}' for name, _scope, operation in declared_operation_events()
                  if name.startswith('after_') and any(part in operation for part in
                                                       ('add_message', 'add_universe_message', 'add_multi', 'replace_or_add',
                                                        'tool_call_message'))}
        self.assertEqual(set(MESSAGE_ADDED_EVENTS), adding)
        self.assertEqual(len(set(MESSAGE_ADDED_EVENTS)), len(MESSAGE_ADDED_EVENTS))
        self.assertEqual(ACTIVITY_DELETED_EVENT, 'after_kernel_delete_activity_atomic')

    def test_added_messages_reads_single_and_batch_payloads_alike(self):
        kernel = self._parent()
        room_id = self._planned_room(kernel)
        one, two = text('один'), text('два')
        self.assertEqual(added_messages(MessagePayload(activity_id=room_id, message=one)), ((room_id, one),))
        self.assertEqual(added_messages(MessagePayload(activity_id=room_id, message=None)), ())
        self.assertEqual(added_messages(MessagesPayload(items=((room_id, one), (room_id, two)))),
                         ((room_id, one), (room_id, two)))
        # «Заменить или добавить» в ветке замены — правка, не добавление (ТЗ 1.15и): ребёнку она едет вторым уровнем,
        # иначе получатель отбросил бы её по уже известному id и стороны молча разошлись бы.
        self.assertEqual(added_messages(MessageChangePayload(activity_id=room_id, message_id=one.id, message=one,
                                                             data_changed=True, change='replace or add')), ())
        with as_module('tester'):
            replaced = text('замена')
            kernel.activities.kernel_add_message_atomic(room_id, one)
            kernel.activities.kernel_replace_or_add_message_atomic(room_id, one.id, replaced)
        queued = kernel.rooms.remote_room_of(room_id).outbox_snapshot()
        self.assertEqual([m.id for m in queued], [one.id, one.id], 'замена сохраняет id: ребёнку едет то же сообщение')
        self.assertIsInstance(queued[0], Message)
        self.assertEqual((type(queued[1]), queued[1].kind), (FeedChange, FEED_EDITED), 'вторым — правка, не сообщение')
        self.assertEqual(queued[1].message.chunks_non_atomic()[0].text, 'замена')

    def test_a_thread_adding_under_the_lock_while_the_loop_calls_begin_loses_nothing(self):
        """Поток А добавляет сообщения под `KernelLock` (каждое добавление — атомарная операция), поток теста в это
        время переводит комнату из плана в живые: порядок чтения «план, потом живые» против порядка записи «живые,
        потом из плана» — отношение «раньше-позже» через замки словарей, окна потери нет."""
        kernel = self._parent()
        rounds, per_round = 40, 50
        for round_index in range(rounds):
            room_id = self._planned_room(kernel)
            with as_module('tester'):
                adder = spawn_thread(lambda: [self._add(kernel, room_id, f'№{i}') for i in range(per_round)],
                                     sanity=kernel.is_alive, name=f'adder-{round_index}')
            wait_until(lambda: kernel.activities.kernel_get_feed_length_atomic(room_id) >= round_index % per_round,
                       DEADLINE)
            room = kernel.rooms.begin(room_id)
            adder.join(kernel.is_alive)
            self.assertEqual(len(room.outbox_snapshot()), per_round, f'раунд {round_index}: потеря на стыке плана и живых')
            self.assertEqual(len({message.id for message in room.outbox_snapshot()}), per_round)


class _FakeChild:
    """Ребёнок для жнеца: живой до первого убийства; запоминает порядок вызовов."""

    def __init__(self):
        self.calls = []
        self.exit = None
        self.is_closed = False
        self.pid = 1992
        self.stderr_tail = b''

    async def wait_async(self, timeout):
        self.calls.append(('wait', timeout))
        return self.exit

    async def kill_async(self, *, tree=False):
        self.calls.append(('kill', tree))
        self.exit = 9
        return True

    async def terminate_async(self, timeout, *, tree=True):
        code = await self.wait_async(timeout)
        if code is None:
            await self.kill_async(tree=tree)
            code = await self.wait_async(timeout)
        return code

    def kill_non_atomic(self, *, tree=False):
        self.calls.append(('kill_sync', tree))
        self.exit = 9
        return True

    async def close_async(self, **kwargs):
        self.calls.append(('close',))
        self.is_closed = True


class _LoopPumpMixin(_PumpMixin):
    """С работающим циклом тело процессной комнаты стартовало бы и родило бы настоящий процесс; здесь перекачка
    проверяется над локальной комнатой, записанной в план как удалённая (заказ — заглушка): лента настоящая,
    процесса нет."""

    def _planned_room(self, kernel):
        import types
        from kernel.entities.activity import AgentActivityParams
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_agent_room_atomic(None, AgentActivityParams(), 'local')
        room = kernel.activities.kernel_get_activity_atomic(room_id)
        kernel.rooms.plan_remote_room(types.SimpleNamespace(isolation='process', id=room_id, root_id=room.root_id),
                                      AgentActivityParams(), ())
        return room_id


class SenderTest(_LoopPumpMixin, ChannelsAsyncContractCase):
    async def _started(self, kernel, room_id):
        room, peer = self._attach(kernel, room_id)
        await peer.next_unit_async(lambda unit: not Peer.is_message(unit))   # доклад о поддереве при присоединении
        handle = room.start_sender()
        return room, peer, handle

    async def test_backpressure_carries_all_messages_in_order_through_a_stalled_writer(self):
        kernel = self._parent(channel_write_queue_messages=2)
        room_id = self._planned_room(kernel)
        room, peer, handle = await self._started(kernel, room_id)
        room.channel.endpoint.write_gate = False
        for index in range(10):
            self._add(kernel, room_id, f'№{index}')
        self.assertTrue(await wait_until_async(lambda: room.channel.writes_in_flight() == 1))
        await asyncio.sleep(DEADLINE / 100)
        self.assertFalse(handle.is_done(), 'переполнение очереди записи — ожидание, не падение отправителя')
        room.channel.endpoint.write_gate = True
        got = []
        while len(got) < 10:
            unit = await peer.next_unit_async(Peer.is_message)
            self.assertIsNotNone(unit, f'дошло {len(got)} из 10')
            got.append(unit.value.chunks_non_atomic()[0].text)
        self.assertEqual(got, [f'№{index}' for index in range(10)])
        self.assertFalse(handle.is_done())
        self.assertFalse((self.notifications(kernel, 'kernel.task_failed') + self.notifications(kernel, 'errors.reported')))
        self.assertFalse(self.notifications(kernel, 'rooms.backlog'), 'очередь вниз далека от потолка')

    async def test_a_closed_channel_ends_the_sender_quietly(self):
        kernel = self._parent()
        room_id = self._planned_room(kernel)
        room, peer, handle = await self._started(kernel, room_id)
        self._add(kernel, room_id, 'до закрытия')
        self.assertIsNotNone(await peer.next_unit_async(Peer.is_message))
        room.channel.close()
        self._add(kernel, room_id, 'после закрытия')
        await handle.result_async(kernel.is_alive)
        self.assertFalse((self.notifications(kernel, 'kernel.task_failed') + self.notifications(kernel, 'errors.reported')))
        self.assert_no_warnings(kernel)

    async def test_an_encoding_failure_of_one_message_is_an_error_and_the_next_one_goes(self):
        kernel = self._parent(block_corrupted_reaction='raise')
        room_id = self._planned_room(kernel)
        room, peer, handle = await self._started(kernel, room_id)
        from kernel.entities.message import Message
        with as_module('tester'):
            chunk = kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(b'\x19\x92' * 100)
            kernel.blocks.kernel_mark_block_corrupted_atomic(chunk._block, 'подменён')   # блок — за чанком, тест ядра
            bad = kernel.activities.kernel_add_message_atomic(room_id, Message((chunk,)))
        self._add(kernel, room_id, 'следующее')
        unit = await peer.next_unit_async(Peer.is_message)
        self.assertIsNotNone(unit)
        self.assertEqual(unit.value.chunks_non_atomic()[0].text, 'следующее')
        errors = self.notifications(kernel, 'rooms.message_not_sent', SEVERITY_ERROR)
        self.assertEqual(len(errors), 1)
        self.assertIn(bad.value, str(errors[0].payload))
        self.assertFalse(handle.is_done())

    async def test_backlog_beyond_the_ceiling_kills_the_room_after_warnings(self):
        kernel = self._parent(channel_write_queue_messages=2, room_outbox_messages=8)
        room_id = self._planned_room(kernel)
        room, peer, handle = await self._started(kernel, room_id)
        room.channel.endpoint.write_gate = False
        for index in range(3):
            self._add(kernel, room_id, f'№{index}')
        self.assertTrue(await wait_until_async(lambda: room.channel.writes_in_flight() == 1))
        for index in range(3, 20):                   # очередь вниз растёт: ½ и ¾ потолка — WARNING, сверх — смерть
            self._add(kernel, room_id, f'№{index}')
            if index < 11:                       # очередь вниз: с №3 по №10 — восемь, девятое — сверх
                self.assertFalse(self.notifications(kernel, 'rooms.backlog_overflow'), f'рано: {index}')
        await handle.result_async(kernel.is_alive)
        self.assertTrue(room.channel.is_closed)
        self.assertEqual(room.channel.close_reason, CLOSE_BACKLOG_OVERFLOW)
        warnings = self.notifications(kernel, 'rooms.backlog', SEVERITY_WARNING)
        self.assertEqual(len(warnings), 2, 'по одному предупреждению на переход через ½ и ¾')
        self.assertIn('4 из 8', str(warnings[0].payload))
        self.assertIn('6 из 8', str(warnings[1].payload))
        self.assertEqual(len(self.notifications(kernel, 'rooms.backlog_overflow', SEVERITY_ERROR)), 1)
        room.child = _FakeChild()                    # текст краха — с причиной смерти, не только с кодом выхода
        self.assertIn('очередь вниз переполнена', room._crash_text(1))
        room.channel.endpoint.write_gate = True


class ReaperTest(_LoopPumpMixin, ChannelsAsyncContractCase):
    async def test_a_closed_channel_with_a_living_child_means_kill_at_once(self):
        kernel = self._parent()
        room_id = self._planned_room(kernel)
        room, _peer = self._attach(kernel, room_id)
        room.child = _FakeChild()
        room.channel.close()
        await room.reap_async()
        self.assertEqual(room.child.calls[0], ('kill', True), 'канал закрыт — `finish` не уйдёт, дедлайн не ждём')
        self.assertEqual(room.exit_code, 9)
        self.assertTrue(room.child.is_closed)


class ReaperWithoutLoopTest(_PumpMixin, ChannelsContractCase):
    def test_reap_without_an_event_loop_reports_and_kills_synchronously(self):
        kernel = self._parent()
        self.assertIsNone(kernel.event_loop)
        room_id = self._planned_room(kernel)
        room = kernel.rooms.begin(room_id)
        room.child = _FakeChild()
        kernel.rooms.reap(room)
        self.assertEqual(room.child.calls, [('kill_sync', True)])
        self.assertIsNone(kernel.rooms.remote_room_of(room_id), 'из живых снята')
        self.assertEqual(len(self.notifications(kernel, 'rooms.reaper_without_loop', SEVERITY_ERROR)), 1)
