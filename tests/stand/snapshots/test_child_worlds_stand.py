# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15б п.10 на настоящих процессах: режим перечня «дочерние миры» — процессная комната в I-кадре
(запись процесса с pid ребёнка), «появился» в P после рождения и «исчез» в P после снова."""
from kernel.entities.activity import ToolLaunchParams
from kernel.snapshots import PROCESSES_CHILD_WORLDS
from kernel.snapshots import records as frame_records
from tests.stand.process_rooms._support import CHILD_DEADLINE, ProcessRoomStandCase, as_module, text, wait_until_async

PERIOD = 0.05


class ChildWorldsStandTest(ProcessRoomStandCase):
    def _records(self, frame, label):
        return tuple(record for record in frame.records if record.label == label)

    async def test_process_room_is_a_child_world_in_frames(self):
        kernel = await self.parent_kernel(snapshot_facts_period=PERIOD)
        with as_module('tester'):
            from kernel.snapshots import CaptureSettings
            context = kernel.snapshots.kernel_create_capture_context_atomic(
                CaptureSettings(processes=PROCESSES_CHILD_WORLDS))
        self.assertTrue(await wait_until_async(lambda: kernel.snapshots.facts_state().collections >= 1))
        context.capture_frame()
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(
                None, ToolLaunchParams('stand_hang_named', (('name', 'snap_child_root'),)), 'process')
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('snap_child_root')[0],
                                               CHILD_DEADLINE), 'ребёнок поднялся')
        pid = kernel.rooms.child_process_of(room_id).pid
        self.assertTrue(await wait_until_async(lambda: pid in kernel.snapshots.facts_state().pids(PROCESSES_CHILD_WORLDS),
                                               CHILD_DEADLINE))
        delta = context.try_capture_p_frame()
        appeared = self._records(delta, frame_records.LABEL_PROCESS_APPEARED)
        self.assertEqual([(r.fields[1], r.fields[2]) for r in appeared], [(PROCESSES_CHILD_WORLDS, pid)])
        self.assertEqual(appeared[0].fields[3], f'world:{room_id.value}', 'имя дочернего мира — его комната')
        full = context.capture_i_frame()[1]
        self.assertIn(pid, {r.fields[2] for r in self._records(full, frame_records.LABEL_PROCESS)})
        self.assertIsNotNone(self._activity(full, room_id), 'оболочка процессной комнаты — в I родителя')
        with as_module('tester'):
            kernel.activities.kernel_add_message_atomic(room_id, text('стоп'))
        await self.gone(kernel, room_id)
        self.assertTrue(await wait_until_async(lambda: pid not in kernel.snapshots.facts_state().pids(PROCESSES_CHILD_WORLDS),
                                               CHILD_DEADLINE))
        delta = context.try_capture_p_frame()
        self.assertEqual([r.fields[2] for r in self._records(delta, frame_records.LABEL_PROCESS_DISAPPEARED)], [pid])
        self.assert_no_warnings(kernel)

    @staticmethod
    def _activity(frame, activity_id):
        for record in frame.records:
            if record.label == frame_records.LABEL_ACTIVITY and record.fields[1] == activity_id.value:
                return record
        return None
