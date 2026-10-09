# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15б п.3: P содержит только изменившееся по журналу; схлопывание по канону 090 §1.3 — десять добавок
к одному сообщению — одна запись, мета «a→b→a» — записи нет, рождение и смерть активности между кадрами — обе
записи есть; глобальные — переход «начало→конец»."""
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from tests.contract.kernel.snapshots._support import SnapshotsContractCase, as_module, frame_records


class CoalescingTest(SnapshotsContractCase):
    def _world(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel)
        context.capture_frame()
        return kernel, room_id, root_id, context

    def test_ten_appends_to_one_message_become_one_appended_record(self):
        kernel, room_id, root_id, context = self._world()
        message_id = self.add(kernel, root_id, 'старт')
        context.capture_frame()
        with as_module('tester'):
            for index in range(10):
                kernel.activities.kernel_append_chunk_atomic(root_id, message_id, TextChunk(f' +{index}'))
        frame = context.try_capture_p_frame()
        appended = self.records(frame, frame_records.LABEL_MESSAGE_APPENDED)
        self.assertEqual(len(appended), 1, 'десять добавок — одна запись')
        self.assertEqual(appended[0].fields[2], message_id.value)
        chunks = frame_records.appended_chunks(appended[0])
        self.assertEqual([chunk.fields[4] for chunk in chunks], [f' +{index}' for index in range(10)],
                         'в записи — только добавленные чанки, по порядку')
        self.assertEqual(self.records(frame, frame_records.LABEL_MESSAGE_CHANGED), (), 'конечный вид не дублируется')

    def test_append_mixed_with_another_change_is_the_final_view(self):
        kernel, room_id, root_id, context = self._world()
        message_id = self.add(kernel, root_id, 'старт')
        context.capture_frame()
        with as_module('tester'):
            kernel.activities.kernel_append_chunk_atomic(root_id, message_id, TextChunk(' хвост'))
            kernel.activities.kernel_remove_chunk_atomic(root_id, message_id, 0)
        frame = context.try_capture_p_frame()
        self.assertEqual(self.records(frame, frame_records.LABEL_MESSAGE_APPENDED), ())
        changed = self.records(frame, frame_records.LABEL_MESSAGE_CHANGED)
        self.assertEqual(len(changed), 1)
        texts = [chunk.fields[4] for chunk in frame_records.message_chunks(frame_records.message_of(changed[0]))]
        self.assertEqual(texts, [' хвост'], 'записан конечный вид сообщения')

    def test_message_born_in_the_window_absorbs_its_changes(self):
        kernel, room_id, root_id, context = self._world()
        message_id = self.add(kernel, root_id, 'новое')
        with as_module('tester'):
            kernel.activities.kernel_append_chunk_atomic(root_id, message_id, TextChunk(' ещё'))
            kernel.activities.kernel_get_message_atomic(root_id, message_id).meta.set(AREA_SEMILOCAL, 'k', 1)
        frame = context.try_capture_p_frame()
        added = self.records(frame, frame_records.LABEL_MESSAGE_ADDED)
        self.assertEqual(len(added), 1)
        self.assertEqual(self.records(frame, frame_records.LABEL_MESSAGE_CHANGED), ())
        self.assertEqual(self.records(frame, frame_records.LABEL_MESSAGE_APPENDED), ())
        self.assertEqual(self.records(frame, frame_records.LABEL_META_SET), (), 'мета нового сообщения — внутри него')
        message = frame_records.message_of(added[0])
        self.assertEqual([c.fields[4] for c in frame_records.message_chunks(message)], ['новое', ' ещё'])
        self.assertIn((AREA_SEMILOCAL, 'k', 'tester', 1), frame_records.meta_pairs(frame_records.message_meta(message)))

    def test_message_added_and_removed_in_one_window_gives_both_records(self):
        kernel, room_id, root_id, context = self._world()
        message_id = self.add(kernel, root_id, 'мигнуло')
        with as_module('tester'):
            kernel.activities.kernel_remove_message_atomic(root_id, message_id)
        frame = context.try_capture_p_frame()
        self.assertEqual(len(self.records(frame, frame_records.LABEL_MESSAGE_ADDED)), 1)
        removed = self.records(frame, frame_records.LABEL_MESSAGE_REMOVED)
        self.assertEqual([r.fields[2] for r in removed], [message_id.value])

    def test_activity_meta_round_trip_is_not_written_and_transition_is(self):
        kernel, room_id, root_id, context = self._world()
        with as_module('tester'):
            meta = kernel.activities.kernel_get_activity_meta_atomic(root_id)
            meta.set(AREA_SEMILOCAL, 'flag', 'a')
        context.capture_frame()
        with as_module('tester'):
            meta.set(AREA_SEMILOCAL, 'flag', 'b')
            meta.set(AREA_SEMILOCAL, 'flag', 'a')
            meta.set(AREA_SEMILOCAL, 'other', 1)
            meta.set(AREA_SEMILOCAL, 'other', 2)
            meta.set(AREA_SEMILOCAL, 'gone', 1)
            meta.delete(AREA_SEMILOCAL, 'gone')
        frame = context.try_capture_p_frame()
        sets = {(r.fields[3], r.fields[4]): r.fields[6] for r in self.records(frame, frame_records.LABEL_META_SET)}
        self.assertNotIn((AREA_SEMILOCAL, 'flag'), sets, 'a→b→a — тождество, не пишется')
        self.assertEqual(sets[(AREA_SEMILOCAL, 'other')], 2, 'переход начало→конец')
        self.assertNotIn((AREA_SEMILOCAL, 'gone'), sets)
        self.assertEqual(self.records(frame, frame_records.LABEL_META_DELETED), (),
                         'ключа не было и нет — тождество, записи удаления нет')
        self.assertTrue(all(r.fields[1] == 'activity' and r.fields[2] == root_id.value
                            for r in self.records(frame, frame_records.LABEL_META_SET)))

    def test_meta_deleted_is_written_when_the_key_existed_before_the_window(self):
        kernel, room_id, root_id, context = self._world()
        with as_module('tester'):
            meta = kernel.activities.kernel_get_activity_meta_atomic(root_id)
            meta.set(AREA_SEMILOCAL, 'doomed', 1)
        context.capture_frame()
        with as_module('tester'):
            meta.delete(AREA_SEMILOCAL, 'doomed')
        frame = context.try_capture_p_frame()
        deleted = self.records(frame, frame_records.LABEL_META_DELETED)
        self.assertEqual([(r.fields[3], r.fields[4]) for r in deleted], [(AREA_SEMILOCAL, 'doomed')])

    def test_activity_birth_and_death_in_one_window_are_both_recorded(self):
        kernel, room_id, root_id, context = self._world()
        agent_id = self.agent(kernel, room_id)
        with as_module('tester'):
            kernel.activities.kernel_delete_activity_atomic(agent_id)
        frame = context.try_capture_p_frame()
        created = self.records(frame, frame_records.LABEL_ACTIVITY_CREATED)
        removed = self.records(frame, frame_records.LABEL_ACTIVITY_REMOVED)
        self.assertEqual([frame_records.activity_of(r).fields[1] for r in created], [agent_id.value])
        self.assertEqual([r.fields[1] for r in removed], [agent_id.value])
        order = [r.label for r in frame.records if r.label in (frame_records.LABEL_ACTIVITY_CREATED,
                                                                 frame_records.LABEL_ACTIVITY_REMOVED)]
        self.assertEqual(order, [frame_records.LABEL_ACTIVITY_CREATED, frame_records.LABEL_ACTIVITY_REMOVED],
                         'жизненный цикл едет в порядке событий')

    def test_global_variables_collapse_to_a_transition(self):
        kernel, room_id, root_id, context = self._world()
        with as_module('tester'):
            kernel.globals.kernel_global_set_atomic('snap_a', 1)
            kernel.globals.kernel_global_set_atomic('snap_gone', 1)
        context.capture_frame()
        with as_module('tester'):
            kernel.globals.kernel_global_set_atomic('snap_a', 2)
            kernel.globals.kernel_global_set_atomic('snap_a', 3)
            kernel.globals.kernel_global_delete_atomic('snap_gone')
            kernel.globals.kernel_global_set_atomic('snap_new', 'x')
        frame = context.try_capture_p_frame()
        sets = {r.fields[1]: r.fields[2] for r in self.records(frame, frame_records.LABEL_GLOBAL_SET)}
        self.assertEqual(sets, {'snap_a': 3, 'snap_new': 'x'})
        self.assertEqual([r.fields[1] for r in self.records(frame, frame_records.LABEL_GLOBAL_DELETED)], ['snap_gone'])
        self.assert_no_warnings(kernel)
