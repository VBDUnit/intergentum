# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15б п.6: функции состояния модулей зовутся под замком с замером; медленный модуль → WARNING с именем;
упавший → ERROR, записи нет, кадр отдан; `prev_i`/`prev_p_list` пер-контекстны; пер-туловая пара зовётся по каждой
инструментальной активности выборки, для комнат — нет; лямбда отдаёт только тул-активности выборки данного модуля;
состояние чужого типа — ERROR, записи нет; состояние ядра (счётчики таймаутов) — в I."""
import dataclasses

from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.snapshots import BODIES_LIMIT, BODIES_SKIP, FRAME_I, FRAME_P, CaptureInfo
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase, frame_records, module_state


class ModuleStateTest(SnapshotsAsyncContractCase):
    async def _world(self, set_name='stateful'):
        kernel = self.make_snapshot_kernel(strict_errors=False)  # модуль snap_broken набора падает в get_i_state нарочно: обычный режим ошибок (080 §2)
        self.load(kernel, set_name)
        room_id, root_id = self.room(kernel)
        return kernel, room_id, root_id

    def _states(self, frame, label=frame_records.LABEL_MODULE_STATE):
        return {r.fields[1]: (r.fields[2], r.fields[3]) for r in self.records(frame, label)}

    async def test_i_state_is_taken_under_the_lock_and_p_state_is_pure(self):
        kernel, room_id, root_id = await self._world()
        state = module_state('snap_counter')
        # Оповещения выключены: падение и медлительность соседних модулей — тоже события интервала, и с ними P не пуст.
        context = self.context(kernel, notifications=False)
        frame = context.capture_frame()
        self.assertEqual(len(state.I_CALLS), 1)
        under_lock, operation, tool_ids, _capture = state.I_CALLS[0]
        self.assertTrue(under_lock, 'get_i_state — внутри атомарной операции снятия')
        self.assertEqual(operation, 'snapshots.capture_i')
        self.assertEqual(tool_ids, ())
        self.assertEqual(self._states(frame)['snap_counter'], ('i', {'count': 0, 'tools': 0}))
        state.COUNT = 5
        delta = context.try_capture_p_frame()
        self.assertEqual(state.P_CALLS[-1][0], {'count': 0, 'tools': 0}, 'prev_i — своё I-представление')
        self.assertEqual(state.P_CALLS[-1][1], ())
        self.assertEqual(self._states(delta)['snap_counter'], ('p', {'count': 5}))
        self.assertTrue(context.try_capture_p_frame().is_degenerate, 'ничего не изменилось → None → записи нет')
        self.assertEqual(state.P_CALLS[-1][1], ({'count': 5},), 'prev_p_list растёт только отданными записями')
        self.assert_no_warnings(kernel, allowed=('snapshots.slow_module_state', 'errors.reported'))

    async def test_recorder_is_per_context(self):
        kernel, room_id, root_id = await self._world()
        state = module_state('snap_counter')
        first = self.context(kernel, notifications=False)
        second = self.context(kernel, notifications=False)
        first.capture_frame()
        state.COUNT = 1
        second.capture_frame()
        self.assertEqual(self._states(first.try_capture_p_frame())['snap_counter'], ('p', {'count': 1}))
        self.assertTrue(second.try_capture_p_frame().is_degenerate, 'у второго база с count=1 — дифа нет')
        state.COUNT = 2
        self.assertEqual(self._states(second.try_capture_p_frame())['snap_counter'], ('p', {'count': 2}))
        self.assertEqual(self._states(first.try_capture_p_frame())['snap_counter'], ('p', {'count': 2}))

    async def test_slow_module_warns_and_broken_module_is_left_out(self):
        kernel, room_id, root_id = await self._world()
        context = self.context(kernel)
        frame = context.capture_frame()
        states = self._states(frame)
        self.assertIn('snap_slow', states)
        self.assertNotIn('snap_broken', states, 'упавший модуль — без записи, кадр отдан')
        slow = self.notifications(kernel, 'snapshots.slow_module_state', SEVERITY_WARNING)
        self.assertTrue(slow and all('snap_slow' in str(n.payload) for n in slow))
        failed = [n for n in self.notifications(kernel, 'errors.reported', SEVERITY_ERROR)
                  if n.payload['kind'] == 'module_state_error']                  # доклад воронки 080 (заход 1.16)
        self.assertTrue(failed and all(n.payload['culprit'] == 'snap_broken' for n in failed))
        module_state('snap_counter').COUNT = 1
        delta = context.try_capture_p_frame()
        self.assertEqual(set(self._states(delta)), {'snap_counter'}, 'медленный отдал None, упавший — без записи')
        self.assertGreaterEqual(len(self.notifications(kernel, 'snapshots.slow_module_state', SEVERITY_WARNING)), 2)

    async def test_invalid_state_value_is_an_error_not_a_frame_failure(self):
        kernel, room_id, root_id = await self._world('invalid')
        context = self.context(kernel)
        frame = context.capture_frame()
        self.assertEqual(frame.kind, FRAME_I)
        self.assertNotIn('snap_invalid', self._states(frame))
        errors = self.notifications(kernel, 'snapshots.module_state_invalid', SEVERITY_ERROR)
        self.assertTrue(errors and 'snap_invalid' in str(errors[0].payload))

    async def test_module_state_can_be_switched_off_per_context(self):
        kernel, room_id, root_id = await self._world()
        context = self.context(kernel, module_state=False)
        frame = context.capture_frame()
        self.assertEqual(self._states(frame), {})
        self.assertEqual(module_state('snap_counter').I_CALLS, [])

    async def test_tool_pair_is_called_per_tool_activity_but_not_for_rooms(self):
        kernel, room_id, root_id = await self._world()
        state = module_state('snap_counter')
        held = self.launch(kernel, root_id, 'snap_hold')
        other = self.launch(kernel, root_id, 'snap_hold')
        self.assertTrue(await self.wait_for(lambda: len(kernel.tools.kernel_get_running_tools_atomic()) >= 2))
        context = self.context(kernel)
        frame = context.capture_frame()
        self.assertEqual(sorted(a.value for a in state.TOOL_I_CALLS), sorted((held.value, other.value)))
        tool_states = self._states(frame, frame_records.LABEL_TOOL_STATE)
        self.assertEqual(tool_states, {held.value: ('i', {'tool': 'snap_hold'}), other.value: ('i', {'tool': 'snap_hold'})})
        self.assertNotIn(room_id.value, tool_states, 'для комнат пер-туловая пара не зовётся')
        self.assertEqual(set(state.I_CALLS[-1][2]), {held, other}, 'лямбда отдаёт тул-активности модуля')
        kernel_state = self.records(frame, frame_records.LABEL_KERNEL_STATE)
        self.assertEqual(len(kernel_state), 1, 'состояние ядра — счётчики таймаутов тулов')
        delta = context.try_capture_p_frame()
        self.assertEqual(sorted(a.value for a in state.TOOL_P_CALLS), sorted((held.value, other.value)))
        self.assertEqual(self._states(delta, frame_records.LABEL_TOOL_STATE), {}, 'None — не менялось')
        state.TOOL_P_VALUE = {'step': 1}
        delta = context.try_capture_p_frame()
        self.assertEqual(self._states(delta, frame_records.LABEL_TOOL_STATE),
                         {held.value: ('p', {'step': 1}), other.value: ('p', {'step': 1})})
        with_rooms = self.context(kernel, rooms=(room_id,))
        self.assertEqual(set(self._states(with_rooms.capture_frame(), frame_records.LABEL_TOOL_STATE)),
                         {held.value, other.value})

    async def test_lambda_sees_only_the_selection(self):
        kernel, room_id, root_id = await self._world()
        state = module_state('snap_counter')
        other_room, other_root = self.room(kernel)
        inside = self.launch(kernel, root_id, 'snap_hold')
        outside = self.launch(kernel, other_root, 'snap_hold')
        self.assertTrue(await self.wait_for(lambda: len(kernel.tools.kernel_get_running_tools_atomic()) >= 2))
        context = self.context(kernel, rooms=(room_id,))
        frame = context.capture_frame()
        self.assertEqual(state.I_CALLS[-1][2], (inside,))
        self.assertEqual(set(self._states(frame, frame_records.LABEL_TOOL_STATE)), {inside.value})
        self.assertEqual(self._states(frame)['snap_counter'], ('i', {'count': 0, 'tools': 1}))


class CaptureInfoTest(SnapshotsAsyncContractCase):
    """ТЗ 1.15е-0 §2: функции состояния получают описание захвата — какой контекст, чей, какой кадр, с какими
    настройками; описание — неизменяемый снимок полей, без живых объектов."""

    async def test_state_functions_see_which_context_calls_them(self):
        kernel = self.make_snapshot_kernel(strict_errors=False)  # модуль snap_broken набора падает в get_i_state нарочно: обычный режим ошибок (080 §2)
        self.load(kernel, 'stateful')
        room_id, root_id = self.room(kernel)
        state = module_state('snap_counter')
        plain = self.context(kernel, notifications=False)
        narrow = self.context(kernel, notifications=False, rooms=(room_id,), through=True, bodies=BODIES_SKIP)
        plain.capture_frame()
        info = state.I_CALLS[-1][3]
        self.assertIsInstance(info, CaptureInfo)
        self.assertEqual((info.context_id, info.owner, info.kind, info.number, info.base),
                         (plain.id, 'tester', FRAME_I, 1, None))
        self.assertFalse(info.through)
        self.assertIsNone(info.selection, 'весь мир процесса')
        self.assertEqual(info.cascade_id, plain.cascade_id)
        narrow.capture_frame()
        info = state.I_CALLS[-1][3]
        self.assertEqual(info.context_id, narrow.id)
        self.assertTrue(info.through)
        self.assertEqual(info.selection, (room_id.value,))
        self.assertEqual(info.bodies, BODIES_SKIP)
        self.assertIsNone(info.bodies_limit, 'лимит — только у политики limit')
        limited = self.context(kernel, notifications=False, bodies=BODIES_LIMIT, bodies_limit=4096)
        limited.capture_frame()
        info = state.I_CALLS[-1][3]
        self.assertEqual((info.bodies, info.bodies_limit), (BODIES_LIMIT, 4096), 'решение владельца 23.10')
        state.COUNT = 1
        plain.try_capture_p_frame()
        info = state.P_CALLS[-1][3]
        self.assertEqual((info.context_id, info.kind, info.number, info.base), (plain.id, FRAME_P, 2, 1))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            info.kind = FRAME_I
        for value in dataclasses.astuple(info):
            self.assertIsInstance(value, (str, int, bool, tuple, type(None)), 'снимок полей, не живые объекты')

    async def test_tool_pair_gets_the_same_capture_info(self):
        kernel = self.make_snapshot_kernel(strict_errors=False)  # модуль snap_broken набора падает в get_i_state нарочно: обычный режим ошибок (080 §2)
        self.load(kernel, 'stateful')
        room_id, root_id = self.room(kernel)
        state = module_state('snap_counter')
        self.launch(kernel, root_id, 'snap_hold')
        self.assertTrue(await self.wait_for(lambda: len(kernel.tools.kernel_get_running_tools_atomic()) >= 1))
        context = self.context(kernel, notifications=False)
        context.capture_frame()
        self.assertEqual(len(state.TOOL_CAPTURES), 1)
        self.assertEqual(state.TOOL_CAPTURES[0], state.I_CALLS[-1][3], 'одно описание на кадр для всех вызовов')
        context.try_capture_p_frame()
        self.assertEqual(state.TOOL_CAPTURES[-1].kind, FRAME_P)
