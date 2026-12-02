# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15б п.1–2: постулат снимков (кадр несёт снимки сообщений и мет, не ссылки), первый `capture_frame()` —
I, дальше без изменений — вырожденный P в 4 байта, `try_capture_p_frame()` до первого I — `None`,
`capture_i_frame()` — пара (хвостовой P с накопленным | None, I); заголовок кадра — хеш ядра, среда, эпоха, мир."""
import asyncio

from kernel.entities.meta import AREA_SEMILOCAL
from kernel.serialization.format import EMPTY_MAGIC
from kernel.serialization.structural.kinds import LABEL_TOOL_LAUNCH_PARAMS
from kernel.snapshots import FRAME_I, FRAME_P
from tests.contract.kernel.snapshots._support import (SnapshotsAsyncContractCase, SnapshotsContractCase, as_module,
                                                       frame_records)
from tests.contract.kernel.tools_manager._support import A


class FrameKindsTest(SnapshotsContractCase):
    def test_first_frame_is_i_then_degenerate_p_until_something_changes(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel)
        self.assertIsNone(context.try_capture_p_frame(), 'до первого I базы нет: P дать нельзя')
        first = context.capture_frame()
        self.assertEqual(first.kind, FRAME_I)
        self.assertEqual(first.number, 1)
        self.assertIsNotNone(self.activity_record(first, root_id), 'корневая выборки — в I')
        empty = context.capture_frame()
        self.assertEqual((empty.kind, empty.base, empty.number), (FRAME_P, 1, 2))
        self.assertEqual(empty.bytes, EMPTY_MAGIC, 'ничего не произошло — вырожденный P целиком 4 байта')
        self.assertTrue(empty.is_degenerate)
        self.assertEqual(self.unpack(empty.bytes), (), 'вырожденный блок читается как пустой')
        self.add(kernel, root_id, 'привет')
        changed = context.try_capture_p_frame()
        self.assertEqual(changed.kind, FRAME_P)
        self.assertEqual(len(self.records(changed, frame_records.LABEL_MESSAGE_ADDED)), 1)
        self.assertEqual(changed.base, 2, 'база P — состояние на момент прошлого кадра любой буквы')
        self.assert_no_warnings(kernel)

    def test_capture_i_frame_returns_the_tail_p_and_the_i(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel)
        tail, first = context.capture_i_frame()
        self.assertIsNone(tail, 'буфер пуст — хвостового P нет')
        self.assertEqual(first.kind, FRAME_I)
        self.add(kernel, root_id, 'раз')
        tail, second = context.capture_i_frame()
        self.assertEqual((tail.kind, second.kind), (FRAME_P, FRAME_I))
        self.assertEqual((tail.number, second.number, tail.base), (2, 3, 1))
        self.assertEqual(len(self.records(tail, frame_records.LABEL_MESSAGE_ADDED)), 1, 'накопленное — в хвосте')
        self.assertEqual(self.feed_texts(self.activity_record(second, root_id))[-1], 'раз')
        self.assertEqual(context.capture_frame().bytes, EMPTY_MAGIC, 'после I буфер пуст')

    def test_frame_header_names_the_world_and_the_code(self):
        kernel = self.make_snapshot_kernel()
        self.room(kernel)
        context = self.context(kernel)
        frame = context.capture_frame()
        header = self.header(frame)
        self.assertEqual(header.kind, FRAME_I)
        self.assertEqual(header.kernel_hash, kernel.code_hash)
        self.assertEqual(header.environment, kernel.environment)
        self.assertEqual(header.epoch, kernel.activities.world_epoch)
        self.assertEqual(header.world, tuple(kernel.globals.store_identity))
        self.assertEqual(header.context_id, context.id)
        self.assertEqual(header.pid, kernel.acts.kernel_get_act_atomic('sys.pid').run().value)
        self.assertIsNotNone(header.time)
        # То же — из байтов, стороной без ядра: заголовок — первая запись блока.
        unpacked = self.unpack(frame.bytes)
        self.assertEqual(frame_records.parse_header(unpacked[0]).kernel_hash, kernel.code_hash)


class PostulateTest(SnapshotsContractCase):
    def test_a_mutation_after_capture_is_not_visible_in_the_frame(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        message_id = self.add(kernel, root_id, 'до')
        with as_module('tester'):
            kernel.activities.kernel_get_activity_meta_atomic(root_id).set(AREA_SEMILOCAL, 'mark', 'before')
        context = self.context(kernel)
        frame = context.capture_frame()
        # Мутируем мир ПОСЛЕ снятия: лента, мета сообщения, мета активности.
        self.add(kernel, root_id, 'после')
        with as_module('tester'):
            message = kernel.activities.kernel_get_message_atomic(root_id, message_id)
            message.meta.set(AREA_SEMILOCAL, 'late', 1)
            kernel.activities.kernel_get_activity_meta_atomic(root_id).set(AREA_SEMILOCAL, 'mark', 'after')
        record = self.activity_record(frame, root_id)
        self.assertEqual(self.feed_texts(record)[-1], 'до')
        meta = frame_records.meta_pairs(frame_records.activity_meta(record))
        self.assertIn((AREA_SEMILOCAL, 'mark', 'tester', 'before'), meta)
        self.assertNotIn((AREA_SEMILOCAL, 'mark', 'tester', 'after'), meta)
        messages = frame_records.feed_messages(frame_records.activity_feed(record))
        message_meta = frame_records.meta_pairs(frame_records.message_meta(messages[-1]))
        self.assertFalse(any(name == 'late' for _, name, _, _ in message_meta))
        # И по байтам: сторона без ядра видит то же.
        unpacked = [v for v in self.unpack(frame.bytes)
                    if getattr(v, 'label', None) == frame_records.LABEL_ACTIVITY and v.fields[1] == root_id.value]
        self.assertEqual(len(unpacked), 1)
        self.assertEqual(self.feed_texts(unpacked[0])[-1], 'до')

    def test_p_records_are_snapshots_too(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel)
        context.capture_frame()
        message_id = self.add(kernel, root_id, 'первое')
        frame = context.try_capture_p_frame()
        with as_module('tester'):
            kernel.activities.kernel_get_message_atomic(root_id, message_id).meta.set(AREA_SEMILOCAL, 'late', 1)
        added = self.records(frame, frame_records.LABEL_MESSAGE_ADDED)[0]
        pairs = frame_records.meta_pairs(frame_records.message_meta(frame_records.message_of(added)))
        self.assertFalse(any(name == 'late' for _, name, _, _ in pairs), 'в P — снимок сообщения на момент выдачи')


class CaptureRegressionsTest(SnapshotsAsyncContractCase):
    """Дефекты 1.15б, найденные при открытии 1.15в (записка §8.8): состояние ядра и аргументы комнаты с корнем-тулом."""

    async def test_kernel_state_carries_identifier_texts(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)

        async def hold(**kwargs):
            while True:
                await asyncio.sleep(0.02)
        self.register(kernel, 'timed', hold, default_timeout=60)
        held = self.launch(kernel, root_id, 'timed')
        await self.wait_for(lambda: len(kernel.tools.kernel_get_running_tools_atomic()) >= 2)
        context = self.context(kernel, notifications=False)
        frame = context.capture_frame()
        state = self.records(frame, frame_records.LABEL_KERNEL_STATE)
        self.assertEqual(len(state), 1)
        counters = dict(state[0].fields[1])
        self.assertIn(held.value, counters, 'идентификатор — текстом, как у всех записей кадра')
        self.assertIsInstance(counters[held.value], int)
        self.assertEqual(self.unpacked(frame, frame_records.LABEL_KERNEL_STATE)[0].fields[1], state[0].fields[1])

    async def test_tool_rooted_room_arguments_travel(self):
        from kernel.entities.activity import ToolLaunchParams
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)

        async def inner(x, files):
            return None
        self.register(kernel, 'inner', inner, (A('x'), A('files', 'chunks')))
        self.register_tool_room(kernel, 'tool_room', ())
        payload = ToolLaunchParams('inner', (('x', '1'), ('files', ())))
        tool_room = self.launch(kernel, root_id, 'tool_room', (('tool', payload),))
        context = self.context(kernel, notifications=False)
        frame = context.capture_frame()
        record = self.activity_record(frame, tool_room)
        arguments = dict(record.fields[7])
        self.assertEqual((arguments['tool'].label, arguments['tool'].fields[1]), (LABEL_TOOL_LAUNCH_PARAMS, 'inner'),
                         'в записях кадра параметры запуска — структура 0x0107')
        unpacked = {r.fields[1]: r for r in self.unpacked(frame, frame_records.LABEL_ACTIVITY)}[tool_room.value]
        self.assertEqual(dict(unpacked.fields[7])['tool'], payload,
                         'сторона без ядра получает те же параметры запуска')
