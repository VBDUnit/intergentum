# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15б п.8: вето в `capture_context_creating_atomic` → контекст не создан, ошибка называет причину;
подмена в `frame_captured_atomic` убирает запись — в байтах её нет; чужая подмена — ошибка с именем подменившего;
`frame_released_non_atomic` приходит после отдачи байтов, вне замка."""
from kernel.atomic import in_atomic_operation
from kernel.events import FORM_ASYNC_TASK, FORM_SYNC, HandlerResult
from kernel.serialization.record import Record
from kernel.snapshots import (CAPTURE_CONTEXT_CREATING, FRAME_CAPTURED, FRAME_COLLECTED, FRAME_RELEASED,
                              CaptureVetoedError, FrameSubstitutionError)
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase, SnapshotsContractCase, as_module, frame_records


class CaptureEventsTest(SnapshotsContractCase):
    def test_veto_refuses_the_context_with_the_reason(self):
        kernel = self.make_snapshot_kernel()
        self.room(kernel)
        seen = []

        def guard(payload):
            seen.append((payload.owner, payload.settings.bodies))
            return HandlerResult.veto('посторонним снимать нельзя')
        self.subscribe(kernel, CAPTURE_CONTEXT_CREATING, guard, module='security')
        with self.assertRaises(CaptureVetoedError) as caught:
            self.context(kernel, module='stranger')
        self.assertIn('посторонним снимать нельзя', str(caught.exception))
        self.assertIn('security', str(caught.exception))
        self.assertEqual(seen, [('stranger', 'embed')])
        self.assertEqual(kernel.snapshots.contexts_count(), 0)

    def test_substitution_drops_a_record_from_the_bytes(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel)
        context.capture_frame()
        self.add(kernel, root_id, 'секрет')
        self.add(kernel, root_id, 'можно')
        locked = []

        def censor(payload):
            locked.append(in_atomic_operation())
            kept = tuple(r for r in payload.records
                         if not (r.label == frame_records.LABEL_MESSAGE_ADDED
                                 and 'секрет' in frame_records.message_text(frame_records.message_of(r))))
            return HandlerResult.substitute(records=kept)
        self.subscribe(kernel, FRAME_CAPTURED, censor, module='censor')
        frame = context.try_capture_p_frame()
        self.assertEqual(locked, [True], 'событие — под замком, до укладки')
        added = self.records(frame, frame_records.LABEL_MESSAGE_ADDED)
        self.assertEqual([frame_records.message_text(frame_records.message_of(r)) for r in added], ['можно'])
        unpacked = self.unpacked(frame, frame_records.LABEL_MESSAGE_ADDED)
        self.assertEqual(len(unpacked), 1)
        self.assertNotIn(b'\xd1\x81\xd0\xb5\xd0\xba\xd1\x80\xd0\xb5\xd1\x82', frame.bytes, '«секрет» в байтах не едет')

    def test_collected_event_comes_under_the_lock_with_the_plan_before_the_frame_is_packed(self):
        """Вердикт к отчёту 1.15б (вопрос 1): «снимки собраны» — под замком, когда лёгкие снимки уже сняты, а записи
        ещё не уложены; «кадр снят» — позже, с готовыми записями. У `capture_i_frame` с хвостом — два события."""
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel)
        context.capture_frame()
        self.add(kernel, root_id, 'раз')
        order = []

        def collected(payload):
            order.append(('collected', payload.kind, payload.number, payload.base, in_atomic_operation(),
                          payload.context_id, payload.owner, len(payload.plan)))
        self.subscribe(kernel, FRAME_COLLECTED, collected, module='watcher')
        self.subscribe(kernel, FRAME_CAPTURED, lambda p: order.append(('captured', p.kind, p.number)), module='watcher')
        frame = context.try_capture_p_frame()
        self.assertEqual(order[0][:5], ('collected', 'P', frame.number, frame.base, True))
        self.assertEqual(order[0][5:7], (context.id, 'tester'))
        self.assertGreaterEqual(order[0][7], 1, 'план непустой: добавленное сообщение')
        self.assertEqual(order[1], ('captured', 'P', frame.number))
        order.clear()
        self.add(kernel, root_id, 'два')
        tail, whole = context.capture_i_frame()
        self.assertEqual([item[:3] for item in order],
                         [('collected', 'P', tail.number), ('collected', 'I', whole.number),
                          ('captured', 'P', tail.number), ('captured', 'I', whole.number)])
        self.assertTrue(all(item[4] for item in order if item[0] == 'collected'), 'оба — под замком')

    def test_foreign_substitution_is_refused_with_the_owner_named(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel)
        context.capture_frame()
        self.add(kernel, root_id, 'x')
        self.subscribe(kernel, FRAME_CAPTURED,
                       lambda payload: HandlerResult.substitute(records=payload.records + (Record(0x0777, (1,)),)),
                       module='vandal')
        with self.assertRaises(FrameSubstitutionError) as caught:
            context.try_capture_p_frame()
        self.assertIn('vandal', str(caught.exception))
        self.assertIsNone(context.try_capture_p_frame(), 'сорванный кадр теряет базу: дальше честный I')


class FrameReleasedTest(SnapshotsAsyncContractCase):
    async def test_released_event_comes_after_the_bytes_outside_the_lock(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel)
        seen = []

        async def watcher(payload):
            seen.append((payload.kind, payload.number, payload.size, in_atomic_operation()))
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(FRAME_RELEASED, watcher, FORM_ASYNC_TASK)
        sync_seen = []
        self.subscribe(kernel, FRAME_RELEASED, lambda payload: sync_seen.append(in_atomic_operation()), module='sync_watcher')
        frame = context.capture_frame()
        self.assertEqual(sync_seen, [False], 'синхронная подписка на событие вне замка — вне замка')
        self.assertTrue(await self.wait_for(lambda: len(seen) == 1))
        self.assertEqual(seen, [('I', 1, len(frame.bytes), False)])
        self.assert_no_warnings(kernel)
