# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 1.15б п.3: P содержит только изменившееся по журналу; схлопывание по канону 090 §1.3 — десять добавок
к одному сообщению — одна запись, мета «a→b→a» — записи нет, рождение и смерть активности между кадрами — обе
записи есть; глобальные — переход «начало→конец»."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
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

    def test_streaming_concatenation_is_one_text_extended_record(self):
        """ТЗ §2.5а (1.15г): порции стрима, влитые в последний текстовый чанк, едут одной записью «чанк дописан
        текстом» — добавка, позиция, id нового чанка (если он уже рождён: ленивый id снимок не рождает, как у любого
        чанка кадра); ни сообщения целиком, ни добавок."""
        kernel, room_id, root_id, context = self._world()
        message_id = self.add(kernel, root_id, 'старт')
        context.capture_frame()
        with as_module('tester'):
            kernel.activities.kernel_append_chunk_atomic(root_id, message_id, TextChunk(' +1'), concatenate=True)
            kernel.activities.kernel_append_chunk_atomic(root_id, message_id, TextChunk(' +2'), concatenate=True)
        kernel.activities.kernel_get_message_atomic(root_id, message_id).chunks_non_atomic()[0].id     # id рождён до снятия
        frame = context.try_capture_p_frame()
        self.assertEqual(self.records(frame, frame_records.LABEL_MESSAGE_APPENDED), ())
        self.assertEqual(self.records(frame, frame_records.LABEL_MESSAGE_CHANGED), ())
        extended = self.records(frame, frame_records.LABEL_MESSAGE_TEXT_EXTENDED)
        self.assertEqual(len(extended), 1, 'два дописывания — одна запись')
        _v, activity, message, position, chunk_id, addition, meta_delta, after = extended[0].fields
        live = kernel.activities.kernel_get_message_atomic(root_id, message_id).chunks_non_atomic()[0]
        self.assertEqual((activity, message, position), (root_id.value, message_id.value, 0))
        self.assertEqual(chunk_id, live.id.value, 'id нового чанка — получателю для меты по id')
        self.assertEqual((addition, meta_delta, after), (' +1 +2', None, ()))
        self.assertEqual(live.text, 'старт +1 +2')
        # Запас — служебное кадра: 400 байт плюс хеш паспорта машины в заголовке (32 байта и обёртка поля, пакет 6.1)
        # плюс id главной комнаты в заголовке (формат 2) с обёрткой поля.
        main_room = self.header(frame).main_room or ''
        self.assertLess(len(frame.bytes), 2 * len('старт +1 +2') + 400 + 40 + len(main_room.encode()) + 8,
                        'в кадре — добавка, не сообщение целиком')

    def test_text_extension_with_chunks_after_is_one_record(self):
        kernel, room_id, root_id, context = self._world()
        message_id = self.add(kernel, root_id, 'старт')
        context.capture_frame()
        with as_module('tester'):
            kernel.activities.kernel_append_chunk_atomic(root_id, message_id, TextChunk(' +1'), concatenate=True)
            kernel.activities.kernel_append_chunk_atomic(root_id, message_id, TextChunk('код', type_hint='text/x-code'),
                                                         concatenate=True)              # другая подсказка — не склеился
            kernel.activities.kernel_append_chunk_atomic(root_id, message_id, TextChunk(' ещё'))
        frame = context.try_capture_p_frame()
        self.assertEqual(self.records(frame, frame_records.LABEL_MESSAGE_APPENDED), ())
        extended = self.records(frame, frame_records.LABEL_MESSAGE_TEXT_EXTENDED)
        self.assertEqual(len(extended), 1)
        _v, _a, _m, position, _c, addition, _d, after = extended[0].fields
        self.assertEqual((position, addition), (0, ' +1'))
        self.assertEqual([chunk.fields[4] for chunk in after], ['код', ' ещё'], 'чанки после k — в той же записи')
        self.assertEqual([chunk.fields[2] for chunk in after], ['text/x-code', None])

    def test_text_extension_mixed_with_meta_change_is_the_final_view(self):
        kernel, room_id, root_id, context = self._world()
        message_id = self.add(kernel, root_id, 'старт')
        context.capture_frame()
        with as_module('tester'):
            kernel.activities.kernel_append_chunk_atomic(root_id, message_id, TextChunk(' +1'), concatenate=True)
            kernel.activities.kernel_get_message_atomic(root_id, message_id).meta.set(AREA_SEMILOCAL, 'k', 1)
        frame = context.try_capture_p_frame()
        self.assertEqual(self.records(frame, frame_records.LABEL_MESSAGE_TEXT_EXTENDED), ())
        changed = self.records(frame, frame_records.LABEL_MESSAGE_CHANGED)
        self.assertEqual(len(changed), 1)
        self.assertEqual(frame_records.message_text(frame_records.message_of(changed[0])), 'старт +1')

    def test_text_extension_of_a_chunk_born_in_the_window_is_an_appended_record(self):
        kernel, room_id, root_id, context = self._world()
        message_id = self.add(kernel, root_id, 'старт')
        context.capture_frame()
        with as_module('tester'):
            kernel.activities.kernel_append_chunk_atomic(root_id, message_id, TextChunk('код', type_hint='text/x-code'))
            kernel.activities.kernel_append_chunk_atomic(root_id, message_id,
                                                         TextChunk(' дальше', type_hint='text/x-code'), concatenate=True)
        frame = context.try_capture_p_frame()
        self.assertEqual(self.records(frame, frame_records.LABEL_MESSAGE_TEXT_EXTENDED), ())
        self.assertEqual(self.records(frame, frame_records.LABEL_MESSAGE_CHANGED), ())
        appended = self.records(frame, frame_records.LABEL_MESSAGE_APPENDED)
        self.assertEqual(len(appended), 1)
        self.assertEqual([c.fields[4] for c in frame_records.appended_chunks(appended[0])], ['код дальше'],
                         'чанк родился в окне — едет целиком добавкой')

    def test_feed_of_a_room_is_addressed_to_the_root_activity(self):
        """Лента комнаты — лента корневой (концепт 030): в кадре она едет у корневой, и записи P о сообщениях, добавленных
        через идентификатор комнаты, адресуют корневую — иначе одно сообщение жило бы в кадре под двумя адресами."""
        kernel, room_id, root_id, context = self._world()
        context.capture_frame()
        first = self.add(kernel, room_id, 'через комнату')
        with as_module('tester'):
            kernel.activities.kernel_append_chunk_atomic(room_id, first, TextChunk(' +'))
            second = kernel.activities.kernel_add_message_atomic(root_id, Message((TextChunk('через корневую'),)))
            kernel.activities.kernel_append_chunk_atomic(room_id, second, TextChunk(' +'))
            kernel.activities.kernel_remove_message_atomic(room_id, second)
        frame = context.try_capture_p_frame()
        added = self.records(frame, frame_records.LABEL_MESSAGE_ADDED)
        self.assertEqual([record.fields[1] for record in added], [root_id.value, root_id.value])
        self.assertEqual([frame_records.message_text(frame_records.message_of(r)) for r in added],
                         ['через комнату +', 'через корневую +'])
        removed = self.records(frame, frame_records.LABEL_MESSAGE_REMOVED)
        self.assertEqual([(r.fields[1], r.fields[2]) for r in removed], [(root_id.value, second.value)])
        whole = context.capture_i_frame()[1]
        self.assertIsNone(frame_records.activity_feed(self.activity_record(whole, room_id)))
        self.assertEqual(self.feed_texts(self.activity_record(whole, root_id)), ['через комнату +'])


class ChunkIdInFeedTest(SnapshotsContractCase):
    """ТЗ 1.15ж, пакет 6.8 (вердикт 7.3(а), snap-20): id чанка рождается при входе чанка в ленту — добавлением
    сообщения, дописыванием и вставкой чанка; мета чанка ленты, поставленная до первого обращения к id, адресуется в P
    по этому id, а не теряется."""

    def test_ids_are_born_on_entry_and_chunk_meta_reaches_the_frame(self):
        kernel = self.make_snapshot_kernel()
        _room_id, root_id = self.room(kernel)
        context = self.context(kernel)
        message_id = self.add(kernel, root_id, '1992')
        with as_module('tester'):
            kernel.activities.kernel_append_chunk_atomic(root_id, message_id, TextChunk('09'))
            kernel.activities.kernel_insert_chunk_at_atomic(root_id, message_id, 0, TextChunk('05'))
        chunks = kernel.activities.kernel_get_message_atomic(root_id, message_id).chunks_non_atomic()
        self.assertTrue(all(chunk.identifier_generated for chunk in chunks), 'id рождён входом в ленту')
        context.capture_frame()
        with as_module('tester'):
            chunks[1].meta.set(AREA_SEMILOCAL, 'mark', 905)
        frame = context.try_capture_p_frame()
        carriers = [r.fields[2] for r in self.records(frame, frame_records.LABEL_META_SET)]
        self.assertIn(chunks[1].id.value, carriers, 'мета чанка ленты — в P по его id')
        self.release(kernel, context)

