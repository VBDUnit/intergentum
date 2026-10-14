# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Горячая загрузка с ответом (записка `design_bootstrap_and_run.md` §3; вердикт 1(в) разбора bootstrap): снимок
ребёнку несёт номер запроса и инициатора, родитель ждёт ответа до дедлайна. Ответ «применил» — ядро родителя само
заменяет ленту-зеркало оболочки лентой корневой главной комнаты из того же снимка (I и накат хвоста P), не отправляя
её обратно ребёнку; отказ ребёнка — исключение вызывающему, зеркало не тронуто; молчание — исключение по дедлайну.

Сторона ребёнка изображается собеседником `Peer` на канале в памяти: настоящее дерево процессов — стенд bootstrap."""
import asyncio
import dataclasses

from kernel.channels.identity import WorldIdentity
from kernel.channels.kinds import REQUEST_ID_BYTES, ApplySnapshot, WorldReply
from kernel.entities.activity import ISOLATION_PROCESS, ToolLaunchParams
from kernel.snapshots import LoadParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.snapshots import SnapshotApplyRefusedError, SnapshotApplyTimeoutError
from tests.contract.kernel.snapshots._cascade import CascadeContractCase
from tests.contract.kernel.snapshots._support import as_module
from tests.contract.kernel.snapshots.test_nesting_load import _NestingMixin

#: Идентичность мира-ребёнка, за который отвечает собеседник.
CHILD = WorldIdentity('child-1992', 1992, 905, 1995)


class HotApplyReplyTest(_NestingMixin, CascadeContractCase):
    def shell_with_child(self, kernel):
        """Оболочка процессной комнаты с подключённым телом-собеседником и устаревшей лентой-зеркалом."""
        self.register(kernel, 'child_root')
        with as_module('tester'):
            shell = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('child_root', ()),
                                                                     ISOLATION_PROCESS)
        _channel, peer = self.world(kernel, shell.value, shell)
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(shell, Message((TextChunk('устарело'),)))
        return shell, peer

    def source_world(self, kernel, *, tail=False):
        """Снимок мира с главной комнатой: I с «горячо»; по просьбе — хвост P с «хвост»."""
        room_id, root_id = self.room(kernel)
        self.add(kernel, root_id, 'горячо')
        if not tail:
            return self.wait(self.materialize(kernel, self.snapshot_i(kernel, rooms=(room_id,), notifications=False)))
        context = self.context(kernel, rooms=(room_id,), notifications=False)
        try:
            i_frame = context.capture_frame()
            self.add(kernel, root_id, 'хвост')
            p_frame = context.try_capture_p_frame()
        finally:
            self.release(kernel, context)
        return self.wait(self.materialize(kernel, i_frame, (p_frame.bytes,)))

    @staticmethod
    def mirror(kernel, shell):
        activities = kernel.activities
        return [''.join(chunk.text for chunk in activities.kernel_get_message_at_atomic(shell, index).chunks_non_atomic())
                for index in range(activities.kernel_get_feed_length_atomic(shell))]

    def apply(self, kernel, shell, materialized, peer, *, error=None, answer=True, params=None):
        """Горячая загрузка, собеседник отвечает на пришедший снимок (или молчит); вернуть (снимок, итог)."""
        async def run():
            with as_module('tester'):
                task = asyncio.ensure_future(
                    kernel.snapshots.kernel_apply_snapshot_to_room_async(shell, materialized, params))
            unit = await peer.next_unit_async(lambda u: isinstance(u.value, ApplySnapshot))
            snapshot = unit.value
            if answer:
                peer.send_object(WorldReply(snapshot.request_id, snapshot.initiator, CHILD, 0, None, error))
            return snapshot, await task
        return asyncio.run(run())

    def test_the_snapshot_carries_a_request_number_and_the_initiator(self):
        kernel = self.parent()
        materialized = self.source_world(kernel)
        shell, peer = self.shell_with_child(kernel)
        snapshot, outcome = self.apply(kernel, shell, materialized, peer)
        self.assertEqual(len(snapshot.request_id), REQUEST_ID_BYTES)
        self.assertEqual(snapshot.initiator, kernel.channels.world_identity)
        self.assertIsNone(outcome)

    def test_applied_replaces_the_mirror_with_the_root_feed_of_the_snapshot(self):
        kernel = self.parent()
        materialized = self.source_world(kernel)
        shell, peer = self.shell_with_child(kernel)
        self.assertEqual(self.mirror(kernel, shell), ['устарело'])
        self.apply(kernel, shell, materialized, peer)
        self.assertEqual(self.mirror(kernel, shell), ['горячо'], 'зеркало — лента корневой из снимка, не дополнение')
        self.assertTrue(materialized.consumed, 'живые сообщения материализации легли в зеркало — второй раз не лягут')

    def test_the_mirror_follows_the_p_tail_of_the_same_snapshot(self):
        kernel = self.parent()
        materialized = self.source_world(kernel, tail=True)
        shell, peer = self.shell_with_child(kernel)
        self.apply(kernel, shell, materialized, peer)
        self.assertEqual(self.mirror(kernel, shell), ['горячо', 'хвост'])

    def test_the_rebuilt_mirror_is_not_sent_back_down(self):
        kernel = self.parent()
        materialized = self.source_world(kernel, tail=True)
        shell, peer = self.shell_with_child(kernel)
        outbox = kernel.rooms.remote_room_of(shell).outbox_snapshot   # очередь вниз (писателя в contract-тесте нет)
        before = outbox()
        self.apply(kernel, shell, materialized, peer)
        self.assertEqual(outbox(), before, 'перестройка зеркала — не вывод родителя: ребёнку эхом не уходит')

    def test_a_refusal_of_the_child_is_raised_and_the_mirror_is_untouched(self):
        kernel = self.parent()
        materialized = self.source_world(kernel)
        shell, peer = self.shell_with_child(kernel)
        with self.assertRaises(SnapshotApplyRefusedError) as caught:
            self.apply(kernel, shell, materialized, peer, error='SnapshotReferenceError: главной комнаты нет')
        self.assertIn('главной комнаты нет', str(caught.exception))
        self.assertEqual(self.mirror(kernel, shell), ['устарело'])
        self.assertFalse(materialized.consumed)

    def test_silence_of_the_child_ends_with_a_deadline_error(self):
        kernel = self.parent(snapshot_apply_delivery_allowance=0.05)
        materialized = self.source_world(kernel)
        shell, peer = self.shell_with_child(kernel)
        params = dataclasses.replace(materialized.params, deadline=0.05)
        with self.assertRaises(SnapshotApplyTimeoutError):
            self.apply(kernel, shell, materialized, peer, answer=False, params=params)
        self.assertEqual(self.mirror(kernel, shell), ['устарело'])


class RoomFromSnapshotMirrorTest(_NestingMixin, CascadeContractCase):
    def test_a_room_from_snapshot_in_process_mode_mirrors_the_p_tail_too(self):
        """Тот же накат, что у горячей загрузки: зеркало оболочки комнаты из снимка — I и хвост P корневой."""
        kernel = self.parent()
        room_id, root_id = self.room(kernel)
        self.add(kernel, root_id, 'в снимке')
        context = self.context(kernel, rooms=(room_id,), notifications=False)
        try:
            i_frame = context.capture_frame()
            self.add(kernel, root_id, 'в хвосте')
            p_frame = context.try_capture_p_frame()
        finally:
            self.release(kernel, context)
        _host_room, host_root = self.room(kernel)
        materialized = self.wait(self.materialize(kernel, i_frame, (p_frame.bytes,)))
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(room_id)
            kernel.snapshots.kernel_create_room_from_snapshot_long_atomic(materialized, LoadParams(), host_root,
                                                                          ISOLATION_PROCESS)
        self.assertEqual(HotApplyReplyTest.mirror(kernel, room_id), ['в снимке', 'в хвосте'])
        self.assertEqual(kernel.rooms.remote_room_of(room_id).outbox_snapshot(), (),
                         'накат хвоста в зеркало ребёнку не уходит: снимок у него целиком')
