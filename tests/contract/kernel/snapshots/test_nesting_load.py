# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §1 п.35–36, §2.7, §3 «1.15д» п.4 (сторона ядра; записка §9.4): загрузка мира с процессными комнатами —
оболочка вливается «заказанной» с лентой-зеркалом, ребёнок воскрешается из своей линии вложенных кадров (последний
его I в диапазоне и P после него) снимком при старте; линии нет — свежий мир по записи с предупреждением либо обрыв;
комната из снимка в режиме процесса — оболочка с id из снимка и заказ со всем снимком; горячая загрузка живому
ребёнку — объект в его канал; тела контейнерному ребёнку — настройка с четырьмя режимами."""
import asyncio
import dataclasses
import os

from kernel.channels.kinds import ApplySnapshot, LaunchParams
from kernel.entities.activity import (ISOLATION_PROCESS, SHELL_ORDERED, AgentActivityParams, RemoteProcessRoomActivity,
                                      ToolLaunchParams)
from kernel.entities.chunks import TextChunk
from kernel.launch_config import LaunchConfiguration
from kernel.notifications import SEVERITY_WARNING
from kernel.serialization import kernel_serialize_non_atomic
from kernel.serialization.structural import PackContext
from kernel.snapshots import FRAME_I, FRAME_P, LOAD_REPLACE, LoadParams, SnapshotContainerBodiesError
from kernel.snapshots import records as fr
from kernel.snapshots.delivery import CONTAINER_BODIES_ROOT, prepare_bodies_for_container_async
from tests._support import world
from tests.contract.kernel.process_rooms._support import memory_endpoint_pair
from tests.contract.kernel.snapshots._cascade import CascadeContractCase
from tests.contract.kernel.snapshots._support import as_module, world_view
from tests.golden.snapshots import builders

CHILD_I_1 = kernel_serialize_non_atomic(builders.build('empty_world_i'))
CHILD_I_2 = kernel_serialize_non_atomic(builders.build('world_with_module_i'))
LAUNCH = ['--root_room=channel']


def _shell(context, isolation=ISOLATION_PROCESS, tool_name='child_root', root=builders.ROOT_ID, with_feed=True):
    feed = None
    if with_feed:
        feed = fr.feed(1, (builders._message(context, builders.MESSAGE_ID, TextChunk('в зеркале')),))
    return fr.activity(builders.ROOM_ID, 'room', None, None, tool_name, 'tester' if tool_name else None,
                       (('x', 'строка'),) if tool_name else (), False, builders.WHEN, (), False, builders._meta(), feed,
                       root, isolation, SHELL_ORDERED)


def _frame(kind, number, base, *records):
    return kernel_serialize_non_atomic((builders._header(kind, number, base),) + records)


class _NestingMixin:
    """Тесты синхронные (как у процессных комнат): у ядра нет цикла — тела оболочек откладываются до его сигнала, и
    настоящий процесс ребёнка в contract-тесте не рождается (его рождает стенд); асинхронные двери — `wait`."""

    def parent(self, **overrides):
        kernel, _ = self.make_cascade_kernel(launch=LaunchConfiguration.parse(LAUNCH), **overrides)
        return kernel

    @staticmethod
    def wait(coroutine):
        return asyncio.run(coroutine)

    def another(self, kernel, **overrides):
        """Следующее ядро с другими настройками: прежнее остановлено — один `Kernel` на процесс."""
        kernel.shutdown()
        return self.parent(**overrides)

    def crafted_world(self, *, lines=True, tool_name='child_root', root=builders.ROOT_ID):
        """I родителя с оболочкой процессной комнаты и (по просьбе) линией ребёнка в I и в хвосте P."""
        context = PackContext(builders._modes())
        shell = _shell(context, tool_name=tool_name, root=root)
        i_records = [shell, fr.state_of_kernel(())]
        p_records = []
        if lines:
            i_records += [fr.child_frame(builders.ROOM_ID, FRAME_I, 1, None, CHILD_I_1),
                          fr.child_frame(builders.ROOM_ID, FRAME_P, 2, 1, b'\x19\x92')]
            p_records += [fr.child_frame(builders.ROOM_ID, FRAME_I, 3, None, CHILD_I_2),
                          fr.child_frame(builders.ROOM_ID, FRAME_P, 4, 3, b'\x09\x05'),
                          fr.child_frame(builders.ROOM_ID, FRAME_P, 5, 4, b'\x05\x09')]
        i_frame = _frame(FRAME_I, 1, None, *i_records)
        p_frames = (_frame(FRAME_P, 2, 1, *p_records),) if p_records else ()
        return i_frame, p_frames


class RemoteShellsInLoadTest(_NestingMixin, CascadeContractCase):
    def test_shell_is_poured_ordered_with_its_mirror_and_the_child_gets_its_latest_line(self):
        kernel = self.parent()
        i_frame, p_frames = self.crafted_world()
        materialized = self.wait(self.materialize(kernel, i_frame, p_frames))
        self.assertEqual(materialized.frames, (i_frame,) + p_frames, 'материализованный мир помнит исходные байты')
        self.assertIsNone(materialized.bodies_collection)
        self.assertEqual(materialized.child_lines, {builders.ROOM_ID: (CHILD_I_2, (b'\x09\x05', b'\x05\x09'))},
                         'линия ребёнка — последний его I в диапазоне и P после него')
        from kernel.entities.identifiers import RoomId
        room_id = RoomId(builders.ROOM_ID)
        outcome = self.set_snapshot(kernel, materialized)
        self.assertEqual(outcome.activities, 1, 'корневая процессной комнаты живёт в ребёнке — у родителя её нет')
        room = kernel.activities.kernel_get_activity_atomic(room_id)
        self.assertIsInstance(room, RemoteProcessRoomActivity)
        self.assertEqual(room.shell_state, SHELL_ORDERED)
        self.assertEqual(room.root_id.value, builders.ROOT_ID)
        self.assertEqual([m.chunks_non_atomic()[0].text
                          for m in kernel.activities.kernel_get_feed_messages_non_atomic(room_id)], ['в зеркале'])
        launch = kernel.rooms.planned_launch(room_id)
        self.assertIsInstance(launch, LaunchParams)
        self.assertEqual((launch.room_id, launch.root_id.value), (room_id, builders.ROOT_ID))
        self.assertEqual(launch.request, ToolLaunchParams('child_root', (('x', 'строка'),)))
        self.assertEqual(launch.snapshot.i_frame, CHILD_I_2)
        self.assertEqual(launch.snapshot.p_frames, (b'\x09\x05', b'\x05\x09'))
        self.assertEqual(launch.snapshot.params.mode, LOAD_REPLACE)
        self.assertIsNone(launch.snapshot.bodies, 'тела линии ребёнка — только вложенные')
        running = {record.activity_id for record in kernel.tools.kernel_get_running_tools_atomic()}
        self.assertIn(room_id, running, 'запись исполнения оболочки воскрешена (тело — удалённая комната)')
        frame = self.snapshot_i(kernel)
        self.assertEqual(fr.activity_shell_state(self.activity_record(frame, room_id)), SHELL_ORDERED)
        self.assertEqual(self.feed_texts(self.activity_record(frame, room_id)), ['в зеркале'])
        # Кадр собран строителем без ядра — у чанка зеркала нет id: законное предупреждение пакета 6.8.
        self.assert_no_warnings(kernel, allowed=('snapshots.chunk_without_id',))

    def test_without_a_line_a_tool_rooted_shell_starts_fresh_and_a_bare_one_aborts(self):
        kernel = self.parent()
        i_frame, _ = self.crafted_world(lines=False)
        self.set_snapshot(kernel, self.wait(self.materialize(kernel, i_frame)))
        from kernel.entities.identifiers import RoomId
        room_id = RoomId(builders.ROOM_ID)
        launch = kernel.rooms.planned_launch(room_id)
        self.assertEqual(launch.request, ToolLaunchParams('child_root', (('x', 'строка'),)))
        self.assertIsNone(launch.snapshot, 'линии нет — свежий мир по записи')
        self.assertEqual(len(self.notifications(kernel, 'snapshots.child_line_missing', SEVERITY_WARNING)), 1)
        bare_i, _ = self.crafted_world(lines=False, tool_name=None)
        self.set_snapshot(kernel, self.wait(self.materialize(kernel, bare_i)))
        self.assertIsNone(kernel.rooms.planned_launch(room_id), 'параметры корня жили в ребёнке — заказать нечего')
        running = {record.activity_id for record in kernel.tools.kernel_get_running_tools_atomic()}
        self.assertIn(room_id, running, 'тело оболочки — обрыв с текстом, запись исполнения есть')
        self.assertEqual(len(self.notifications(kernel, 'snapshots.child_line_missing', SEVERITY_WARNING)), 2)

    def test_room_from_snapshot_in_process_mode_orders_a_child_with_the_whole_snapshot(self):
        kernel = self.parent()
        room_id, root_id = self.room(kernel)
        self.add(kernel, root_id, 'в снимке')
        frame = self.snapshot_i(kernel, rooms=(room_id,), notifications=False)
        host_room, host_root = self.room(kernel)
        materialized = self.wait(self.materialize(kernel, frame))
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(room_id)
            created = kernel.snapshots.kernel_create_room_from_snapshot_long_atomic(materialized, LoadParams(), host_root,
                                                                                   ISOLATION_PROCESS)
        self.assertEqual(created, room_id, 'идентификаторы — из снимка')
        shell = kernel.activities.kernel_get_activity_atomic(room_id)
        self.assertIsInstance(shell, RemoteProcessRoomActivity)
        self.assertEqual((shell.root_id, shell.shell_state, shell.emitter_id), (root_id, SHELL_ORDERED, host_root))
        self.assertFalse(kernel.activities.kernel_activity_exists_atomic(root_id), 'корневая поедет в ребёнка')
        launch = kernel.rooms.planned_launch(room_id)
        self.assertEqual((launch.room_id, launch.root_id), (room_id, root_id))
        self.assertEqual(launch.request, AgentActivityParams())
        self.assertEqual(launch.snapshot.i_frame, frame.bytes, 'ребёнку — те самые байты, что проверила фаза 1')
        self.assertEqual(launch.snapshot.params.mode, LOAD_REPLACE)
        self.assertEqual(self.feed_texts(self.activity_record(self.snapshot_i(kernel), room_id)), ['в снимке'],
                         'лента-зеркало оболочки — из снимка: перекачка ребёнка дедупится по id')

    def test_apply_snapshot_to_a_channel_closed_during_packing_is_an_error_not_silence(self):
        """ТЗ 1.15ж, пакет 3.4 (snap-22): канал закрылся за время укладки — снимок не доставлен, дверь бросает."""
        from kernel.activities import ActivityParamsError
        kernel = self.parent()
        room_id, root_id = self.room(kernel)
        self.add(kernel, root_id, 'горячо')
        frame = self.snapshot_i(kernel, rooms=(room_id,), notifications=False)
        materialized = self.wait(self.materialize(kernel, frame))
        self.register(kernel, 'child_root')
        with as_module('tester'):
            shell = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('child_root', ()),
                                                                     ISOLATION_PROCESS)
        channel, _peer = self.world(kernel, shell.value, shell)
        original = channel.protocol.encode_object_async

        async def encode_then_close(value):
            result = await original(value)
            channel.close()                                   # тело отключилось, пока укладывали
            return result
        channel.protocol.encode_object_async = encode_then_close
        with as_module('tester'), self.assertRaises(ActivityParamsError):
            self.wait(kernel.snapshots.kernel_apply_snapshot_to_room_async(shell, materialized))

    def test_apply_snapshot_goes_to_an_attached_child_only(self):
        from kernel.activities import ActivityParamsError
        kernel = self.parent()
        room_id, root_id = self.room(kernel)
        self.add(kernel, root_id, 'горячо')
        frame = self.snapshot_i(kernel, rooms=(room_id,), notifications=False)
        materialized = self.wait(self.materialize(kernel, frame))
        self.register(kernel, 'child_root')
        with as_module('tester'):
            shell = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('child_root', ()),
                                                                     ISOLATION_PROCESS)
        with as_module('tester'), self.assertRaises(ActivityParamsError):
            self.wait(kernel.snapshots.kernel_apply_snapshot_to_room_async(shell, materialized))   # тела ещё нет
        with as_module('tester'), self.assertRaises(ActivityParamsError):
            self.wait(kernel.snapshots.kernel_apply_snapshot_to_room_async(room_id, materialized))  # локальная комната
        _channel, peer = self.world(kernel, shell.value, shell)

        async def apply_unanswered():
            with as_module('tester'):
                task = asyncio.ensure_future(kernel.snapshots.kernel_apply_snapshot_to_room_async(shell, materialized))
            unit = await peer.next_unit_async(lambda u: isinstance(u.value, ApplySnapshot))
            task.cancel()                                     # ответ и зеркало — `test_hot_apply_reply.py`
            return unit
        unit = self.wait(apply_unanswered())
        self.assertIsNotNone(unit)
        self.assertEqual(unit.value.i_frame, frame.bytes)
        self.assertEqual(unit.value.params.mode, LOAD_REPLACE)
        self.assertFalse(materialized.consumed, 'пересылка снимка ребёнку мир родителя не трогает')


class ContainerBodiesPolicyTest(_NestingMixin, CascadeContractCase):
    def _container_world(self):
        context = PackContext(builders._modes())
        return _frame(FRAME_I, 1, None, _shell(context, isolation='container'), fr.state_of_kernel(()))

    def test_refuse_stops_before_any_mutation(self):
        kernel = self.parent(container_enabled=True, snapshot_container_bodies='refuse')
        before = world_view(self.snapshot_i(kernel))
        materialized = self.wait(self.materialize(kernel, self._container_world()))
        with self.assertRaises(SnapshotContainerBodiesError):
            self.set_snapshot(kernel, materialized)
        self.assertEqual(world_view(self.snapshot_i(kernel)), before, 'мир не тронут')

    def test_stub_pours_the_shell_without_a_child(self):
        from kernel.entities.identifiers import RoomId
        kernel = self.parent(container_enabled=True, snapshot_container_bodies='stub')
        self.set_snapshot(kernel, self.wait(self.materialize(kernel, self._container_world())))
        room_id = RoomId(builders.ROOM_ID)
        self.assertEqual(kernel.activities.kernel_get_activity_atomic(room_id).isolation, 'container')
        self.assertIsNone(kernel.rooms.planned_launch(room_id), 'ребёнок не заказан — тело-обрыв с причиной')
        self.assertTrue(self.notifications(kernel, 'snapshots.container_stubbed', SEVERITY_WARNING))

    def test_mount_rewrites_paths_under_the_shared_dir_and_handles_strangers_by_the_overflow_rule(self):
        folder = self.tmp_dir()
        kernel = self.parent(container_enabled=True, snapshot_container_bodies='mount', container_bodies_dir=folder)
        inside = os.path.join(folder, '1992.body')
        snapshot = ApplySnapshot(b'\x19', (), {'1992': inside, '0905': b'\x09\x05', '0509': '/elsewhere/0509.body'},
                                 LoadParams())
        with self.assertRaises(SnapshotContainerBodiesError):
            self.wait(prepare_bodies_for_container_async(kernel, snapshot))
        lenient = self.another(kernel, container_enabled=True, snapshot_container_bodies='mount',
                               container_bodies_dir=folder, snapshot_container_bodies_overflow='corrupt')
        prepared = self.wait(prepare_bodies_for_container_async(lenient, snapshot))
        self.assertEqual(prepared.bodies, {'1992': f'{CONTAINER_BODIES_ROOT}/1992.body', '0905': b'\x09\x05'},
                         'путь под общим каталогом — в пространство контейнера; байты — как есть; чужой путь выброшен')
        self.assertEqual(prepared.i_frame, snapshot.i_frame)
        self.assertEqual(prepared.params, dataclasses.replace(snapshot.params, missing_body='corrupted'),
                         'выброшенное тело — чанк ошибочный у ребёнка: политика едет в параметрах загрузки')
        self.assertTrue(self.notifications(lenient, 'snapshots.container_body_dropped', SEVERITY_WARNING))
        from kernel.rooms.launch import container_command
        command = container_command(lenient, [], name='room_golden')
        self.assertIn(f'{folder}:{CONTAINER_BODIES_ROOT}:ro', command, 'каталог тел примонтирован только на чтение')
        bare = self.another(lenient, container_enabled=True, snapshot_container_bodies='mount')
        with self.assertRaises(SnapshotContainerBodiesError):
            self.wait(prepare_bodies_for_container_async(bare, snapshot))                # каталог не задан

    def test_inline_reads_files_within_limits(self):
        folder = self.tmp_dir()
        small = os.path.join(folder, 'small.body')
        big = os.path.join(folder, 'big.body')
        world.write_bytes(small, b'\x05' * 64)
        world.write_bytes(big, b'\x09' * 4096)
        kernel = self.parent(container_enabled=True, snapshot_container_bodies='inline',
                             snapshot_container_inline_chunk_bytes=1024, snapshot_container_inline_total_bytes=8192)
        prepared = self.wait(prepare_bodies_for_container_async(kernel, ApplySnapshot(b'', (), {'s': small, 'b': b'\x19'},
                                                                                        LoadParams())))
        self.assertEqual(prepared.bodies, {'s': b'\x05' * 64, 'b': b'\x19'})
        with self.assertRaises(SnapshotContainerBodiesError):
            self.wait(prepare_bodies_for_container_async(kernel, ApplySnapshot(b'', (), {'b': big}, LoadParams())))
        lenient = self.another(kernel, container_enabled=True, snapshot_container_bodies='inline',
                               snapshot_container_inline_chunk_bytes=1024, snapshot_container_inline_total_bytes=8192,
                               snapshot_container_bodies_overflow='corrupt')
        prepared = self.wait(prepare_bodies_for_container_async(lenient, ApplySnapshot(b'', (), {'b': big, 's': small},
                                                                                         LoadParams())))
        self.assertEqual(prepared.bodies, {'s': b'\x05' * 64}, 'слишком большое тело выброшено, остальное едет')
        total = self.another(lenient, container_enabled=True, snapshot_container_bodies='inline',
                             snapshot_container_inline_chunk_bytes=100, snapshot_container_inline_total_bytes=100)
        with self.assertRaises(SnapshotContainerBodiesError):
            self.wait(prepare_bodies_for_container_async(total, ApplySnapshot(b'', (), {'a': small, 'c': small},
                                                                             LoadParams())))
