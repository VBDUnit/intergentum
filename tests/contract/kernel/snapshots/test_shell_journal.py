# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 1.6 (snap-01, snap-21, snap-06): оболочка процессной комнаты в журнале и в загрузке.
Записи журнала о ленте-зеркале адресуют саму оболочку (её корневая живёт в ребёнке и в кадре родителя её нет по
построению), поэтому I+P с сообщением, пришедшим в зеркало после I, материализуется; у сквозного контекста записи о
зеркале оболочки, чья комната в выборке, отбрасываются (копия ленты одна — во вложенном кадре). Поиск сообщения и
чанка «по всему миру» (переход меты из хвоста) пропускает только локальную комнату — зеркало оболочки своё. В хвосте
рождённая удалённая комната вливается одной оболочкой, локальная — парой с корневой из того же окна; локальная без
корневой — отказ на фазе 1, мир не тронут."""
import asyncio

from kernel.entities.activity import SHELL_ORDERED, ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.launch_config import LaunchConfiguration
from kernel.serialization import kernel_serialize_non_atomic
from kernel.serialization.structural import PackContext
from kernel.snapshots import FRAME_I, FRAME_P, SnapshotReferenceError
from kernel.snapshots import records as fr
from tests.contract.kernel.snapshots._support import SnapshotsContractCase, as_module, frame_records, world_view
from tests.golden.snapshots import builders

LAUNCH = ['--root_room=channel']


class _ShellMixin:
    """Тесты синхронные (как у процессных комнат): у ядра нет цикла — тела оболочек откладываются до его сигнала, и
    настоящий процесс ребёнка в contract-тесте не рождается (его рождает стенд); материализация — асинхронная дверь
    под `wait`, вливание — синхронное, вне цикла (иначе цикл прицепился бы к ядру и тела оболочек стартовали бы)."""

    @staticmethod
    def wait(coroutine):
        return asyncio.run(coroutine)

    def parent(self, **overrides):
        kernel = self.make_snapshot_kernel(launch=LaunchConfiguration.parse(LAUNCH), **overrides)
        self.register(kernel, 'child_root', arguments=())
        return kernel

    def another(self, kernel, **overrides):
        kernel.shutdown()
        return self.parent(**overrides)

    def remote_room(self, kernel):
        with as_module('tester'):
            return kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('child_root', ()), 'process')

    def local_room(self, kernel):
        with as_module('tester'):
            room_id = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('child_root', ()), 'local')
        return room_id, kernel.activities.kernel_get_activity_atomic(room_id).root_id


class MirrorJournalTest(_ShellMixin, SnapshotsContractCase):
    def test_a_message_into_the_mirror_after_i_is_addressed_to_the_shell_and_the_pair_loads(self):
        kernel = self.parent()
        room_id = self.remote_room(kernel)
        self.add(kernel, room_id, 'в зеркале до I')
        context = self.context(kernel, notifications=False)
        i_frame = context.capture_frame()
        added = self.add(kernel, room_id, 'в зеркале после I')
        p_frame = context.try_capture_p_frame()
        self.release(kernel, context)
        records = self.records(p_frame, frame_records.LABEL_MESSAGE_ADDED)
        self.assertEqual([record.fields[1] for record in records], [room_id.value],
                         'запись о зеркале адресует оболочку: её корневой в кадре родителя нет по построению')
        self.assertEqual([record.fields[1] for record in self.records(p_frame, frame_records.LABEL_ACTIVITY_CREATED)], [])
        fresh = self.another(kernel)
        outcome = self.set_snapshot(fresh, self.wait(self.materialize(fresh, i_frame, (p_frame,))))
        self.assertEqual(outcome.activities, 1)
        shell = fresh.activities.kernel_get_activity_atomic(room_id)
        self.assertEqual(shell.shell_state, SHELL_ORDERED)
        length = fresh.activities.kernel_get_feed_length_atomic(room_id)
        texts = [''.join(c.text for c in fresh.activities.kernel_get_message_at_atomic(room_id, i).chunks_non_atomic())
                 for i in range(length)]
        self.assertEqual(texts, ['в зеркале до I', 'в зеркале после I'])
        self.assertIsNotNone(fresh.activities.kernel_get_message_atomic(room_id, added))

    def test_a_through_context_with_the_room_in_selection_drops_mirror_records(self):
        kernel = self.parent()
        room_id = self.remote_room(kernel)
        other_room, other_root = self.local_room(kernel)
        context = self.context(kernel, notifications=False, through=True)
        i_frame = context.capture_frame()
        self.add(kernel, room_id, 'уедет вложенным кадром ребёнка')
        self.add(kernel, other_room, 'локальная — в хвосте')
        p_frame = context.try_capture_p_frame()
        self.release(kernel, context)
        records = self.records(p_frame, frame_records.LABEL_MESSAGE_ADDED)
        self.assertEqual([record.fields[1] for record in records], [other_root.value],
                         'сквозной контекст: копия ленты оболочки одна — во вложенном кадре, в P её записей нет')
        fresh = self.another(kernel)
        outcome = self.set_snapshot(fresh, self.wait(self.materialize(fresh, i_frame, (p_frame,))))
        self.assertEqual(outcome.activities, 3)
        self.assertEqual(fresh.activities.kernel_get_activity_atomic(room_id).shell_state, SHELL_ORDERED)

    def test_a_through_context_drops_mirror_records_of_a_shell_torn_down_in_the_same_window(self):
        """Письмо сессии GUI 09.11, тот же род ошибки: что делать с записью, решается при сборке кадра, а оболочки,
        снесённой между кадрами, в реестре уже нет — её зеркальные записи не должны уехать в P родителя."""
        kernel = self.parent()
        room_id = self.remote_room(kernel)
        context = self.context(kernel, notifications=False, through=True)
        i_frame = context.capture_frame()
        self.add(kernel, room_id, 'уедет вложенным кадром ребёнка')
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(room_id)
        p_frame = context.try_capture_p_frame()
        self.release(kernel, context)
        self.assertEqual(self.records(p_frame, frame_records.LABEL_MESSAGE_ADDED), (),
                         'запись о зеркале снесённой оболочки в P родителя не идёт')
        self.assertEqual([record.fields[1] for record in self.records(p_frame, frame_records.LABEL_ACTIVITY_REMOVED)],
                         [room_id.value])
        fresh = self.another(kernel)
        self.set_snapshot(fresh, self.wait(self.materialize(fresh, i_frame, (p_frame,))))
        self.assertIsNone(fresh.activities.kernel_find_activity_atomic(room_id), 'I+P грузится: оболочки нет')

    def test_meta_of_a_mirror_message_set_in_the_tail_is_applied(self):
        """snap-21: переход меты сообщения зеркала из хвоста находит его поиском «по всему миру»."""
        kernel = self.parent()
        room_id = self.remote_room(kernel)
        message_id = self.add(kernel, room_id, 'в зеркале')
        context = self.context(kernel, notifications=False)
        i_frame = context.capture_frame()
        message = kernel.activities.kernel_get_message_atomic(room_id, message_id)
        with as_module('tester'):
            message.meta.set(AREA_GLOBAL, 'mark', 1992)
            kernel.activities.kernel_append_chunk_atomic(room_id, message_id, TextChunk(' +'))
            chunk = message.chunks_non_atomic()[-1]
            chunk.meta.set(AREA_GLOBAL, 'chunk_mark', 905)
        p_frame = context.try_capture_p_frame()
        self.release(kernel, context)
        self.assertEqual(kernel.activities.kernel_find_message_anywhere_long_atomic(message_id)[0], room_id,
                         'зеркало оболочки — своя лента, поиск по миру её видит')
        self.assertEqual(kernel.activities.kernel_find_chunk_anywhere_long_atomic(chunk.id)[0], room_id)
        fresh = self.another(kernel)
        self.set_snapshot(fresh, self.wait(self.materialize(fresh, i_frame, (p_frame,))))
        restored = fresh.activities.kernel_get_message_atomic(room_id, message_id)
        with as_module('tester'):
            self.assertEqual(restored.meta.get(AREA_GLOBAL, 'mark'), 1992)
            self.assertEqual(restored.chunks_non_atomic()[-1].meta.get(AREA_GLOBAL, 'chunk_mark'), 905)

    def test_edits_of_the_mirror_are_change_records_of_the_shell_and_adds_alone_stay_adds(self):
        """ТЗ 1.15и §1.4: правка и удаление в зеркале (второй уровень канала кладёт их дверью ядра) пишутся в хвост
        записями правки и удаления по адресу оболочки и вливаются; хвост, где в зеркало только добавляли, — как
        раньше, одни добавления (регрессии набора записей нет)."""
        kernel = self.parent()
        room_id = self.remote_room(kernel)
        kept = self.add(kernel, room_id, 'останется')
        context = self.context(kernel, notifications=False)
        i_frame = context.capture_frame()
        gone = self.add(kernel, room_id, 'уйдёт')
        only_adds = context.try_capture_p_frame()
        self.assertEqual([self.records(only_adds, label) for label in (frame_records.LABEL_MESSAGE_CHANGED,
                                                                       frame_records.LABEL_MESSAGE_REMOVED)], [(), ()])
        self.assertEqual(len(self.records(only_adds, frame_records.LABEL_MESSAGE_ADDED)), 1)
        with as_module('tester'):
            kernel.activities.kernel_replace_or_add_message_atomic(
                room_id, kept, Message((TextChunk('осталась правка 1992'),), identifier=kept))
            kernel.activities.kernel_remove_message_atomic(room_id, gone)
        p_frame = context.try_capture_p_frame()
        self.release(kernel, context)
        changed = self.records(p_frame, frame_records.LABEL_MESSAGE_CHANGED)
        removed = self.records(p_frame, frame_records.LABEL_MESSAGE_REMOVED)
        self.assertEqual(([r.fields[1] for r in changed], [r.fields[1:] for r in removed]),
                         ([room_id.value], [(room_id.value, gone.value)]), 'правка и удаление — по адресу оболочки')
        self.assertEqual(self.records(p_frame, frame_records.LABEL_MESSAGE_ADDED), ())
        fresh = self.another(kernel)
        self.set_snapshot(fresh, self.wait(self.materialize(fresh, i_frame, (only_adds, p_frame))))
        length = fresh.activities.kernel_get_feed_length_atomic(room_id)
        texts = [''.join(c.text for c in fresh.activities.kernel_get_message_at_atomic(room_id, i).chunks_non_atomic())
                 for i in range(length)]
        self.assertEqual(texts, ['осталась правка 1992'])

    def test_a_local_room_is_still_addressed_to_its_root(self):
        kernel = self.parent()
        room_id, root_id = self.local_room(kernel)
        context = self.context(kernel, notifications=False)
        context.capture_frame()
        self.add(kernel, room_id, 'через комнату')
        p_frame = context.try_capture_p_frame()
        self.release(kernel, context)
        self.assertEqual([r.fields[1] for r in self.records(p_frame, frame_records.LABEL_MESSAGE_ADDED)], [root_id.value])
        message_id = self.add(kernel, root_id, 'в корневую')
        self.assertEqual(kernel.activities.kernel_find_message_anywhere_long_atomic(message_id)[0], root_id,
                         'у локальной комнаты лента общая с корневой: находится у корневой, не дважды')


class TailRoomsTest(_ShellMixin, SnapshotsContractCase):
    def test_a_remote_room_born_in_the_tail_loads_as_an_ordered_shell(self):
        """snap-06: процессная комната, рождённая в окне P, — штатный случай: корневая живёт в ребёнке."""
        kernel = self.parent()
        context = self.context(kernel, notifications=False)
        i_frame = context.capture_frame()
        room_id = self.remote_room(kernel)
        self.add(kernel, room_id, 'в зеркало новорождённой')
        p_frame = context.try_capture_p_frame()
        self.release(kernel, context)
        created = self.records(p_frame, frame_records.LABEL_ACTIVITY_CREATED)
        self.assertEqual(len(created), 1, 'оболочка рождена в хвосте одна — корневой у родителя нет')
        fresh = self.another(kernel)
        before = fresh.activities.mutation_count
        outcome = self.set_snapshot(fresh, self.wait(self.materialize(fresh, i_frame, (p_frame,))))
        self.assertEqual(outcome.activities, 1)
        shell = fresh.activities.kernel_get_activity_atomic(room_id)
        self.assertEqual(shell.shell_state, SHELL_ORDERED)
        # Комната от программной двери (имени тула у оболочки нет): линии ребёнка в снимке нет, параметры корня жили
        # в ребёнке — оболочка влита с телом-обрывом и предупреждением (ТЗ 1.15 §1 п.35), заказа ребёнку нет.
        self.assertIsNone(fresh.rooms.planned_launch(room_id))
        self.assertTrue(self.notifications(fresh, 'snapshots.child_line_missing'))
        self.assertGreater(fresh.activities.mutation_count, before)

    def test_a_local_room_born_in_the_tail_loads_with_its_root_from_the_same_window(self):
        kernel = self.parent()
        context = self.context(kernel, notifications=False)
        i_frame = context.capture_frame()
        room_id, root_id = self.local_room(kernel)
        self.add(kernel, room_id, 'через комнату')
        p_frame = context.try_capture_p_frame()
        self.release(kernel, context)
        self.assertEqual(len(self.records(p_frame, frame_records.LABEL_ACTIVITY_CREATED)), 2)
        fresh = self.another(kernel)
        outcome = self.set_snapshot(fresh, self.wait(self.materialize(fresh, i_frame, (p_frame,))))
        self.assertEqual(outcome.activities, 2)
        self.assertEqual(fresh.activities.kernel_get_activity_atomic(room_id).root_id, root_id)

    def test_a_local_room_without_its_root_in_the_tail_is_refused_in_phase_one(self):
        kernel = self.parent()
        context = PackContext(builders._modes())
        room = fr.activity(builders.ROOM_ID, 'room', None, None, 'child_root', 'tester', (), False, builders.WHEN, (),
                           False, builders._meta(), None, builders.ROOT_ID, 'local', None)
        i_frame = kernel_serialize_non_atomic((builders._header(FRAME_I, 1, None), fr.state_of_kernel(())))
        p_frame = kernel_serialize_non_atomic((builders._header(FRAME_P, 2, 1), fr.activity_created(room)))
        before = kernel.activities.mutation_count
        with self.assertRaises(SnapshotReferenceError) as caught:
            self.wait(self.materialize(kernel, i_frame, (p_frame,)))
        self.assertIn('корневой', str(caught.exception))
        self.assertEqual(kernel.activities.mutation_count, before, 'отказ на фазе 1 — мир не тронут')
        self.assertEqual(world_view(self.snapshot_i(kernel)), {})
