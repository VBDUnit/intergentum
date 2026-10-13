# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 1.8 (snap-05, snap-09, snap-10а): учёт журнала изменений. Контекст, потерявший журнал, обрезку не
держит; WARNING переполнения — по фронту (один раз на полосу); курсор нового контекста — с головы (его первый I не
несёт оповещений до его создания); запись, положенная после выключения журнала потоком, проверившим флаг до выключения,
— чужого поколения, в ленту не попадает; вес считается на `append` — между снятиями память входящих ограничена
потолком; запись тяжелее потолка роняется одна: кадр ребёнка — с WARNING и «полный» этому ребёнку, базы прочих целы."""
from kernel.channels.kinds import ACTION_CAPTURE, REQUEST_FULL, ChildFrame
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.snapshots import FRAME_I, FRAME_P
from kernel.snapshots.journal import ENTRY_NOTIFICATION, ChangeJournal
from sync.collections_concurrent import ConcurrentQueue
from tests.base import FmaosTestCase
from tests.contract.kernel.snapshots._cascade import CascadeAsyncContractCase, is_command
from tests.contract.kernel.snapshots._support import SnapshotsContractCase, as_module, frame_records
from tests.contract.kernel.process_rooms._support import wait_until_async

CEILING = 4096


class JournalTrimAndWarningTest(SnapshotsContractCase):
    def _say(self, kernel, code):
        with as_module('talker'):
            kernel.notifications.kernel_notify_atomic(SEVERITY_INFO, code, 'x')

    def _codes(self, frame):
        return [r.fields[3] for r in self.records(frame, frame_records.LABEL_NOTIFICATION) if r.fields[3].startswith('talker.')]

    def test_a_context_that_never_captures_costs_one_warning_and_does_not_hold_the_journal_after_it(self):
        kernel = self.make_snapshot_kernel(snapshot_journal_max_bytes=CEILING)
        room_id, root_id = self.room(kernel)
        active = self.context(kernel)
        lazy = self.context(kernel)
        active.capture_frame()
        for index in range(60):
            self.add(kernel, root_id, 'x' * 512)
            self.assertEqual(active.try_capture_p_frame().kind, FRAME_P, 'снимающий контекст базу не теряет')
        warnings = self.notifications(kernel, 'snapshots.journal_overflow', SEVERITY_WARNING)
        self.assertEqual(len(warnings), 1, 'переполнение — одно WARNING на полосу, не на каждое снятие')
        self.assertLessEqual(kernel.snapshots.journal_state().weight, CEILING)
        self.assertEqual(kernel.snapshots.journal_state().entries, 0,
                         'потерявший журнал контекст обрезку не держит: после снятия активным журнал пуст')
        self.assertIsNone(lazy.try_capture_p_frame())
        self.assertEqual(lazy.capture_frame().kind, FRAME_I)
        self.add(kernel, root_id, 'после')
        self.assertEqual(lazy.try_capture_p_frame().kind, FRAME_P, 'после I ленивый контекст снова в строю')
        self.assertEqual(len(self.notifications(kernel, 'snapshots.journal_overflow', SEVERITY_WARNING)), 1)

    def test_a_new_context_starts_at_the_head_of_the_journal(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        first = self.context(kernel)
        first.capture_frame()
        self._say(kernel, 'talker.before')
        self.add(kernel, root_id, 'до второго')
        second = self.context(kernel)
        self._say(kernel, 'talker.after')
        self.assertEqual(self._codes(second.capture_frame()), ['talker.after'],
                         'у первого кадра интервал — с создания контекста, не с начала журнала')
        self.assertEqual(self._codes(first.try_capture_p_frame()), ['talker.before', 'talker.after'])
        self.assert_no_warnings(kernel)

    def test_memory_between_captures_is_bounded_by_the_ceiling(self):
        kernel = self.make_snapshot_kernel(snapshot_journal_max_bytes=CEILING)
        room_id, root_id = self.room(kernel)
        context = self.context(kernel)
        context.capture_frame()
        for index in range(1000):
            self.add(kernel, root_id, 'x' * 100)
        state = kernel.snapshots.journal_state()
        self.assertLessEqual(state.weight, CEILING, 'вес считается на укладке записи, не при снятии')
        self.assertLess(state.entries, 100)
        self.assertIsNone(context.try_capture_p_frame(), 'хвост отброшен — база потеряна')
        self.assertEqual(len(self.notifications(kernel, 'snapshots.journal_overflow', SEVERITY_WARNING)), 1)
        frame = context.capture_frame()
        self.assertEqual(frame.kind, FRAME_I)
        self.assertEqual(len(self.feed_texts(self.activity_record(frame, root_id))), 1000)
        self.add(kernel, root_id, 'после')
        self.assertEqual(context.try_capture_p_frame().kind, FRAME_P)


class _RacingQueue(ConcurrentQueue):
    """Очередь, перед укладкой которой срабатывает чужой поток: журнал выключили и очистили."""

    def __init__(self, name, before):
        super().__init__(name)
        self._before = before

    def enqueue(self, item):
        self._before()
        super().enqueue(item)


class JournalGenerationTest(FmaosTestCase):
    def test_an_entry_of_a_cleared_generation_is_discarded_by_drain(self):
        journal = ChangeJournal(CEILING)
        journal.activate(True)
        journal.append(ENTRY_NOTIFICATION, 'живая', 10)
        self.assertFalse(journal.drain())
        self.assertEqual(journal.head, 1)
        raced = []

        def last_context_released():
            if not raced:
                raced.append(True)
                journal.activate(False)
                journal.clear()
                journal.activate(True)                              # новый контекст через минуту
        journal._inbox = _RacingQueue('test.inbox', last_context_released)
        journal.append(ENTRY_NOTIFICATION, 'старого мира', 10)     # флаг проверен до выключения, уложено после
        journal.append(ENTRY_NOTIFICATION, 'нового мира', 10)
        self.assertFalse(journal.drain())
        self.assertEqual(journal.head, 2, 'запись чужого поколения не занумерована')
        self.assertEqual([entry.data for entry in journal.read_from(1)], ['нового мира'])


class OversizedEntryTest(CascadeAsyncContractCase):
    async def _parent(self, **overrides):
        kernel, _ = self.make_cascade_kernel(**overrides)
        channel, peer = self.world(kernel, 'child')
        room_id, root_id = self.room(kernel)
        first = self.context(kernel, notifications=False, through=True)
        second = self.context(kernel, notifications=False, through=True)
        first.capture_frame()
        second.capture_frame()
        await peer.units_async(0.1)
        return kernel, peer, root_id, first, second

    async def test_a_child_frame_heavier_than_the_ceiling_is_dropped_alone_and_the_child_is_asked_for_a_full(self):
        kernel, peer, root_id, first, second = await self._parent(snapshot_journal_max_bytes=64 * 1024)
        self.add(kernel, root_id, 'до кадра')
        peer.send_object(ChildFrame(first.id, FRAME_I, 1, None, b'\x19\x92' * (50 * 1024)))
        self.assertTrue(await wait_until_async(
            lambda: bool(self.notifications(kernel, 'snapshots.journal_entry_dropped', SEVERITY_WARNING))))
        text = self.notifications(kernel, 'snapshots.journal_entry_dropped', SEVERITY_WARNING)[0].payload
        self.assertIn('child', text, 'предупреждение называет мир')
        commands = [c for c in await self.commands_async(peer, 0.3) if c.action == ACTION_CAPTURE]
        self.assertEqual([c.request for c in commands], [REQUEST_FULL], 'ребёнку — «полный»: его линия начнётся заново')
        self.assertEqual(self.notifications(kernel, 'snapshots.journal_overflow', SEVERITY_WARNING), ())
        frame = first.try_capture_p_frame()
        self.assertEqual(frame.kind, FRAME_P, 'база заказавшего контекста цела')
        self.assertEqual(len(self.records(frame, frame_records.LABEL_CHILD_FRAME)), 0)
        self.assertEqual(len(self.records(frame, frame_records.LABEL_MESSAGE_ADDED)), 1, 'прочие записи целы')
        self.assertEqual(second.try_capture_p_frame().kind, FRAME_P, 'база чужого контекста цела')
        self.assert_no_warnings(kernel, allowed=('snapshots.journal_entry_dropped',))
