# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Короткий функциональный стенд «журнал не копится» (ТЗ 1.15ж, пакет 5.4, вердикт 9.3): мир стенда снятия (агенты с
лентами, тул-активности с телами, три модуля со состоянием), два контекста (с телами и без), потоки мутаций из нескольких
задач. На каждом круге: пока курсоры стоят, журнал растёт на каждую мутацию; контекст с телами забрал P — журнал держит
отставший (его курсор); забрали оба — журнал пуст, вес нулевой. Это поведение (курсоры догоняют), а не скорость: порогов
в миллисекундах здесь нет, замер пауз под замком — `tests/soak/kernel/snapshots/test_capture_perf.py` (медленный слой).
Круги считаются мутациями, а не секундами: прогон — секунды, и не зависит от нагрузки машины."""
import asyncio

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from tests.contract.kernel.snapshots._support import as_module

from kernel.snapshots import BODIES_EMBED, BODIES_SKIP, FRAME_I, FRAME_P
from tests.contract.kernel.snapshots._capture_world import CaptureWorldCase
from tests.contract.kernel.snapshots._support import module_state

AGENTS = 20
MESSAGES = 30
TOOLS = 4
#: Кругов, потоков мутаций (задач) и мутаций на задачу за круг.
ROUNDS = 12
MUTATORS = 4
PER_MUTATOR = 15


class JournalStandTest(CaptureWorldCase):
    async def _burst(self, kernel, agents, first, count):
        for index in range(first, first + count):
            self.mutate_once(kernel, agents, index)
            await asyncio.sleep(0)                       # отдать цикл: мутаторы чередуются, а не идут подряд

    async def test_journal_does_not_pile_up_while_two_contexts_keep_capturing(self):
        kernel = self.make_snapshot_kernel()
        agents, _root_id = await self.build_capture_world(kernel, AGENTS, MESSAGES, TOOLS)
        with_bodies = self.context(kernel, bodies=BODIES_EMBED)
        without = self.context(kernel, bodies=BODIES_SKIP)
        first = with_bodies.capture_frame()
        self.assertEqual(first.kind, FRAME_I)
        first.release()
        without.capture_frame().release()
        journal = kernel.snapshots.journal_state
        self.assertEqual(journal().entries, 0, 'оба курсора на конце: журнал пуст')
        state = module_state('snap_counter')
        written = 0
        for tick in range(1, ROUNDS + 1):
            state.COUNT = tick
            state.TOOL_P_VALUE = {'tick': tick} if tick % 3 == 0 else None
            await asyncio.gather(*(self._burst(kernel, agents, written + number * PER_MUTATOR, PER_MUTATOR)
                                   for number in range(MUTATORS)))
            written += MUTATORS * PER_MUTATOR
            self.assertGreaterEqual(journal().entries, MUTATORS * PER_MUTATOR, 'курсоры стоят — журнал пишет каждую мутацию')
            frame = await with_bodies.try_capture_p_frame_async()
            self.assertEqual(frame.kind, FRAME_P)
            frame.release()
            self.assertGreaterEqual(journal().entries, MUTATORS * PER_MUTATOR, 'отставший курсор держит журнал')
            frame = await without.try_capture_p_frame_async()
            self.assertEqual(frame.kind, FRAME_P)
            frame.release()
            self.assertEqual((journal().entries, journal().weight), (0, 0), f'круг {tick}: оба забрали — журнал пуст')
        self.assert_no_warnings(kernel)

    async def test_only_the_slow_reader_loses_a_stream_of_extensions(self):
        kernel = self.make_snapshot_kernel(snapshot_journal_max_bytes=16384)
        _, root = self.room(kernel)
        ops = kernel.activities
        with as_module('tester'):
            original = TextChunk('start')
            original.meta.set_many(AREA_GLOBAL, [('service_' + str(i), i) for i in range(100)])
            mid = ops.kernel_add_message_atomic(root, Message((original,)))
        fast, slow = [self.context(kernel, notifications=False) for _ in range(2)]
        base = fast.capture_frame()
        slow.capture_frame().release()
        frames = []
        for batch in range(24):
            with as_module('tester'):
                for index in range(16):
                    ops.kernel_append_chunk_atomic(root, mid, TextChunk('x' * 16), concatenate=True)
                    if batch % 6 == 0 and index == 7:
                        chunk = ops.kernel_get_message_atomic(root, mid).chunks_non_atomic()[0]
                        chunk.meta.set(AREA_GLOBAL, 'marker', batch)
            frame = await fast.try_capture_p_frame_async() if batch % 2 else fast.try_capture_p_frame()
            self.assertEqual(frame.kind, FRAME_P)
            self.assertNotIn(b'service_', frame.bytes)
            frames.append(frame)
        self.assertIsNone(slow.try_capture_p_frame())
        full = slow.capture_frame()
        self.assertEqual(full.kind, FRAME_I)
        for reader in (fast, slow):
            self.release(kernel, reader)
        for initial, tails in ((base, frames), (full, ())):
            await self.load_world(kernel, initial, tails)
            chunk = ops.kernel_get_message_atomic(root, mid).chunks_non_atomic()[0]
            self.assertEqual(chunk.text, 'start' + 'x' * (16 * 16 * 24))
            self.assertEqual(chunk.meta.get(AREA_GLOBAL, 'marker'), 18)
            self.assertEqual(chunk.meta.size(), 101)
        for frame in (base, *frames, full):
            frame.release()
