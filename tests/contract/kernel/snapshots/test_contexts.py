# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15б п.4, п.11: независимость контекстов (курсоры, один снял I — другой тут же отдаёт P), обрезка журнала
по отстающему, потолок журнала → WARNING и отстающий отдаёт I; интервал принудительных I; автоснятие контекста при
выгрузке модуля-создателя; `update_settings` меняет только меняемую группу; выборка «перечень комнат»."""
import asyncio

from kernel.modules import STATE_UNLOADED
from kernel.notifications import SEVERITY_WARNING
from kernel.snapshots import (FRAME_I, FRAME_P, CaptureContextDeadError, CaptureSettings, CaptureSettingsError,
                              MUTABLE_SETTINGS)
from tests.contract.kernel.snapshots._support import (DEADLINE, SnapshotsAsyncContractCase, SnapshotsContractCase,
                                                      frame_records, module_state)


class IndependentContextsTest(SnapshotsContractCase):
    def test_two_contexts_have_their_own_cursors_and_bases(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        first = self.context(kernel)
        second = self.context(kernel)
        first.capture_frame()
        self.add(kernel, root_id, 'один')
        second.capture_frame()                          # I второго — не повод для первого
        frame = first.try_capture_p_frame()
        self.assertEqual(frame.kind, FRAME_P)
        self.assertEqual(len(self.records(frame, frame_records.LABEL_MESSAGE_ADDED)), 1, 'курсор первого — свой')
        self.assertTrue(second.try_capture_p_frame().is_degenerate, 'второй это сообщение уже видел в I')
        self.add(kernel, root_id, 'два')
        self.assertEqual(len(self.records(second.try_capture_p_frame(), frame_records.LABEL_MESSAGE_ADDED)), 1)
        self.assertEqual(len(self.records(first.try_capture_p_frame(), frame_records.LABEL_MESSAGE_ADDED)), 1)
        self.assert_no_warnings(kernel)

    def test_journal_is_trimmed_by_the_slowest_cursor(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        fast = self.context(kernel)
        slow = self.context(kernel)
        fast.capture_frame()
        slow.capture_frame()
        journal = kernel.snapshots.journal_state()
        for index in range(5):
            self.add(kernel, root_id, f'сообщение {index}')
        fast.try_capture_p_frame()
        self.assertEqual(kernel.snapshots.journal_state().entries, 5, 'медленный ещё не забрал — журнал держит')
        slow.try_capture_p_frame()
        self.assertEqual(kernel.snapshots.journal_state().entries, 0, 'оба забрали — журнал пуст')
        self.release(kernel, slow)
        for index in range(3):
            self.add(kernel, root_id, f'ещё {index}')
        self.assertEqual(kernel.snapshots.journal_state().entries, 3)
        self.release(kernel, fast)
        self.add(kernel, root_id, 'никому')
        self.assertEqual(kernel.snapshots.journal_state().entries, 0, 'без контекстов журнал не пишется')
        self.assertEqual(journal.entries, 0)

    def test_journal_overflow_warns_and_the_lagging_context_falls_back_to_i(self):
        kernel = self.make_snapshot_kernel(snapshot_journal_max_bytes=4096)
        room_id, root_id = self.room(kernel)
        fast = self.context(kernel)
        slow = self.context(kernel)
        fast.capture_frame()
        slow.capture_frame()
        for index in range(50):
            self.add(kernel, root_id, 'x' * 512)
            fast.try_capture_p_frame()
        warnings = self.notifications(kernel, 'snapshots.journal_overflow', SEVERITY_WARNING)
        self.assertEqual(len(warnings), 1, 'отставший потерял базу один раз — одно WARNING, обрезку он больше не держит')
        self.assertIsNone(slow.try_capture_p_frame(), 'база потеряна — P дать нельзя')
        frame = slow.capture_frame()
        self.assertEqual(frame.kind, FRAME_I, 'отстающий контекст отдаёт I по следующему capture_frame()')
        self.assertEqual(len(self.feed_texts(self.activity_record(frame, root_id))), 50)
        self.assertEqual(fast.try_capture_p_frame().kind, FRAME_P, 'быстрый контекст не пострадал')

    def test_forced_i_interval_is_a_mutable_setting(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel, i_frame_interval=3)
        kinds = [context.capture_frame().kind for _ in range(7)]
        self.assertEqual(kinds, [FRAME_I, FRAME_P, FRAME_P, FRAME_I, FRAME_P, FRAME_P, FRAME_I])
        context.update_settings(i_frame_interval=None)
        self.assertEqual([context.capture_frame().kind for _ in range(4)], [FRAME_P] * 4)
        self.assertIsNone(context.settings.i_frame_interval)
        with self.assertRaises(CaptureSettingsError):
            context.update_settings(module_state=False)
        with self.assertRaises(CaptureSettingsError):
            context.update_settings(i_frame_interval=0)
        self.assertEqual(set(MUTABLE_SETTINGS), {'i_frame_interval', 'facts_period'})

    def test_settings_are_checked_at_construction(self):
        with self.assertRaises(CaptureSettingsError):
            CaptureSettings(bodies='maybe')
        with self.assertRaises(CaptureSettingsError):
            CaptureSettings(bodies='limit')                       # лимит обязателен
        with self.assertRaises(CaptureSettingsError):
            CaptureSettings(processes='some')
        with self.assertRaises(CaptureSettingsError):
            CaptureSettings(facts=('weather',))
        with self.assertRaises(CaptureSettingsError):
            CaptureSettings(rooms=('not an id',))
        self.assertEqual(CaptureSettings().bodies, 'embed')

    def test_released_context_refuses_and_release_is_idempotent(self):
        kernel = self.make_snapshot_kernel()
        self.room(kernel)
        context = self.context(kernel)
        context.capture_frame()
        context.release()
        self.assertFalse(context.is_alive)
        context.release()
        with self.assertRaises(CaptureContextDeadError):
            context.capture_frame()
        self.assertEqual(kernel.snapshots.contexts_count(), 0)
        self.assert_no_warnings(kernel)

    def test_room_selection_leaves_out_other_rooms_but_keeps_module_state(self):
        kernel = self.make_snapshot_kernel(strict_errors=False)  # модуль snap_broken набора падает в get_i_state нарочно: обычный режим ошибок (080 §2)
        self.load(kernel, 'stateful')
        mine, mine_root = self.room(kernel)
        other, other_root = self.room(kernel)
        nested_id = self.agent(kernel, mine)
        context = self.context(kernel, rooms=(mine,))
        frame = context.capture_frame()
        ids = {r.fields[1] for r in self.records(frame, frame_records.LABEL_ACTIVITY)}
        self.assertEqual(ids, {mine.value, mine_root.value, nested_id.value})
        modules = {r.fields[1] for r in self.records(frame, frame_records.LABEL_MODULE_STATE)}
        self.assertIn('snap_counter', modules, 'состояние модулей едет при любой выборке')
        self.add(kernel, other_root, 'чужое')
        self.add(kernel, mine_root, 'своё')
        delta = context.try_capture_p_frame()
        added = self.records(delta, frame_records.LABEL_MESSAGE_ADDED)
        self.assertEqual([r.fields[1] for r in added], [mine_root.value])


class AutoReleaseTest(SnapshotsAsyncContractCase):
    async def test_context_of_an_unloaded_module_is_released_by_the_kernel(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, 'creator')
        context = module_state('snap_creator').CONTEXT
        self.assertTrue(context.is_alive)
        self.assertEqual(context.owner, 'snap_creator')
        self.assertEqual(kernel.snapshots.contexts_count(), 1)
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        self.assertEqual(kernel.modules.kernel_get_module_info_atomic('snap_creator').state, STATE_UNLOADED)
        self.assertFalse(context.is_alive, 'ядро сняло контекст по журналу регистраций')
        auto = self.notifications(kernel, 'modules.registration_auto_removed', SEVERITY_WARNING)
        self.assertTrue(any('capture_context' in str(n.payload) for n in auto))
