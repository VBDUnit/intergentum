# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Добавление в непустой мир и комната из снимка (ТЗ 1.15 §3 «1.15в» п.4, 10; записка §8.3, вердикты В-1, В-2):
коллизии идентификаторов переименованы согласованно (эмиттеры, комнаты, корневые, родословная, авторы сообщений),
три оси правил слияния, комната из снимка под новым эмиттером с нетронутым остальным миром."""
from kernel.entities.identifiers import AgentActivityId, MessageId, RoomId
from kernel.entities.message import Message
from kernel.notifications import SEVERITY_WARNING
from kernel.serialization import kernel_serialize_non_atomic
from kernel.serialization.structural import PackContext
from kernel.snapshots import LOAD_ADD, LOAD_REPLACE, LoadParams, MergeRules, SnapshotRoomSelectionError
from tests.contract.kernel.snapshots._support import (SnapshotsAsyncContractCase, as_activity, as_module, frame_records,
                                                       world_view)
from kernel.entities.chunks import TextChunk
from tests.golden.snapshots import builders


class _MergeMixin:
    async def diverged(self, kernel):
        """Снимок F и мир, разошедшийся с ним: в комнате R корневая получила новое сообщение («изменённая»),
        агент A снесён («добавленная» в снимке), комната R2 родилась после («удалённая» для снимка)."""
        room_id, root_id = self.room(kernel)
        agent_id = self.agent(kernel, room_id)
        self.add(kernel, root_id, 'раз')
        self.add(kernel, agent_id, 'агент')
        frame = self.snapshot_i(kernel)
        self.add(kernel, root_id, 'два')
        with as_module('tester'):
            kernel.activities.kernel_delete_activity_atomic(agent_id)
        room2, root2 = self.room(kernel)
        return frame, (room_id, root_id, agent_id, room2, root2)

    def texts_of(self, kernel, activity_id):
        return self.texts(kernel, activity_id)


class MergeRulesTest(_MergeMixin, SnapshotsAsyncContractCase):
    async def test_changed_new_added_add_removed_delete(self):
        kernel = self.make_snapshot_kernel()
        frame, (room_id, root_id, agent_id, room2, root2) = await self.diverged(kernel)
        params = LoadParams(mode=LOAD_ADD, merge=MergeRules(added='add', removed='delete', changed='new'))
        outcome = await self.load_world(kernel, frame, params=params)
        self.assertEqual(self.texts_of(kernel, root_id), ['раз'], 'изменённая — версия снимка')
        self.assertTrue(kernel.activities.kernel_activity_exists_atomic(agent_id), 'добавленная — добавлена')
        self.assertEqual(self.texts_of(kernel, agent_id), ['агент'])
        self.assertFalse(kernel.activities.kernel_activity_exists_atomic(room2), 'удалённая — удалена')
        expected = world_view(frame)
        first = expected[root_id.value][11][0][5][0][0]
        self.assertEqual(set(outcome.renames), {first})
        self.assertNotEqual(outcome.renames[first].value, first)

        def remap(value):
            if isinstance(value, tuple):
                return tuple(map(remap, value))
            return outcome.renames[first].value if value == first else value
        self.assertEqual(world_view(self.snapshot_i(kernel)), {k: remap(v) for k, v in expected.items()})
        self.assertTrue(self.notifications(kernel, 'snapshots.combinatorial_load', SEVERITY_WARNING))

    async def test_changed_old_added_skip_removed_keep(self):
        kernel = self.make_snapshot_kernel()
        frame, (room_id, root_id, agent_id, room2, root2) = await self.diverged(kernel)
        before = world_view(self.snapshot_i(kernel))
        params = LoadParams(mode=LOAD_ADD, merge=MergeRules(added='skip', removed='keep', changed='old'))
        await self.load_world(kernel, frame, params=params)
        self.assertEqual(world_view(self.snapshot_i(kernel)), before, 'ни одна ось не разрешила менять мир')

    async def test_each_axis_alone(self):
        kernel = self.make_snapshot_kernel()
        frame, (room_id, root_id, agent_id, room2, root2) = await self.diverged(kernel)
        await self.load_world(kernel, frame, params=LoadParams(mode=LOAD_ADD, merge=MergeRules(
            added='add', removed='keep', changed='old')))
        self.assertTrue(kernel.activities.kernel_activity_exists_atomic(agent_id))
        self.assertTrue(kernel.activities.kernel_activity_exists_atomic(room2))
        self.assertEqual(self.texts_of(kernel, root_id), ['раз', 'два'])
        await self.load_world(kernel, frame, params=LoadParams(mode=LOAD_ADD, merge=MergeRules(
            added='skip', removed='delete', changed='old')))
        self.assertFalse(kernel.activities.kernel_activity_exists_atomic(room2))
        self.assertEqual(self.texts_of(kernel, root_id), ['раз', 'два'])
        await self.load_world(kernel, frame, params=LoadParams(mode=LOAD_ADD, merge=MergeRules(
            added='skip', removed='keep', changed='new')))
        self.assertEqual(self.texts_of(kernel, root_id), ['раз'])

    async def test_tail_records_obey_the_rules(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        context = self.context(kernel, notifications=False)
        base = context.capture_frame()
        from_tail = self.add(kernel, root_id, 'из хвоста')
        tail = context.try_capture_p_frame()
        self.release(kernel, context)
        with as_module('tester'):
            kernel.activities.kernel_remove_message_atomic(root_id, from_tail)   # живой мир разошёлся с хвостом
        self.add(kernel, root_id, 'живое')
        await self.load_world(kernel, base, (tail,), params=LoadParams(mode=LOAD_ADD, merge=MergeRules(
            added='add', removed='keep', changed='old')))
        self.assertEqual(self.texts_of(kernel, root_id), ['живое'], 'изменённая со старым — хвост не применён')
        await self.load_world(kernel, base, (tail,), params=LoadParams(mode=LOAD_ADD, merge=MergeRules(
            added='add', removed='keep', changed='new')))
        self.assertEqual(self.texts_of(kernel, root_id), ['из хвоста'])


class RenameMapTest(_MergeMixin, SnapshotsAsyncContractCase):
    def _foreign_frame(self, room_id, root_id, agent_id):
        """Кадр чужого мира с теми же идентификаторами, но другим временем создания: коллизия, не тождество."""
        context = PackContext(builders._modes())
        root_message = builders._message(context, builders.MESSAGE_ID, TextChunk('чужое'))
        agent_message = context.pack_message_non_atomic(
            Message((TextChunk('от агента'),), author=root_id, identifier=MessageId(builders.MESSAGE_ID_2),
                             time=builders.WHEN))
        root = frame_records.activity(root_id.value, 'agent', room_id.value, room_id.value, None, None, (), False,
                                      builders.WHEN, (), True, builders._meta(), frame_records.feed(0, (root_message,)),
                                      None, None)
        card = frame_records.lineage_card('agent', root_id.value, room_id.value, None)
        agent = frame_records.activity(agent_id.value, 'agent', root_id.value, room_id.value, None, None, (), False,
                                       builders.WHEN, (card,), False, builders._meta(),
                                       frame_records.feed(0, (agent_message,)), None, None)
        room = frame_records.activity(room_id.value, 'room', None, None, None, None, (), False, builders.WHEN, (),
                                      False, builders._meta(), None, root_id.value, 'local')
        return kernel_serialize_non_atomic((builders._header('I', 1, None), room, root, agent))

    async def test_rename_map_is_built_whatever_the_mode(self):
        """ТЗ 1.15ж, пакет 6.9 (вердикт 7.4, snap-18; арх 090): карта переименования при занятом идентификаторе
        строится всегда, не только в режиме «добавление»: материализация не знает, в какую дверь пойдёт мир (комната
        из снимка тоже вливает в живой мир); каждое переименование — WARNING."""
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        agent_id = self.agent(kernel, room_id)
        materialized = await self.materialize(kernel, self._foreign_frame(room_id, root_id, agent_id),
                                              params=LoadParams(mode=LOAD_REPLACE))
        self.assertEqual(set(materialized.renames), {room_id.value, root_id.value, agent_id.value})
        self.assertEqual(len(self.notifications(kernel, 'snapshots.id_renamed', SEVERITY_WARNING)), 3)

    async def test_collisions_are_renamed_consistently(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        agent_id = self.agent(kernel, room_id)
        before = world_view(self.snapshot_i(kernel))
        params = LoadParams(mode=LOAD_ADD, merge=MergeRules())
        materialized = await self.materialize(kernel, self._foreign_frame(room_id, root_id, agent_id), params=params)
        renames = materialized.renames
        self.assertEqual(set(renames), {room_id.value, root_id.value, agent_id.value})
        self.assertIsInstance(renames[room_id.value], RoomId)
        self.assertIsInstance(renames[agent_id.value], AgentActivityId)
        outcome = self.set_snapshot(kernel, materialized, params)
        self.assertEqual(outcome.renames, renames)
        new_room, new_root, new_agent = renames[room_id.value], renames[root_id.value], renames[agent_id.value]
        after = world_view(self.snapshot_i(kernel))
        self.assertEqual({k: v for k, v in after.items() if k in before}, before, 'живой мир не тронут')
        room_view, root_view, agent_view = after[new_room.value], after[new_root.value], after[new_agent.value]
        self.assertEqual(room_view[12], new_root.value, 'корневая комнаты переименована')
        self.assertEqual((root_view[1], root_view[2]), (new_room.value, new_room.value), 'эмиттер и комната корневой')
        self.assertEqual((agent_view[1], agent_view[2]), (new_root.value, new_room.value))
        self.assertEqual(agent_view[8], (('agent', new_root.value, new_room.value, None),), 'родословная')
        self.assertEqual(agent_view[11][0][2], new_root.value, 'автор сообщения агента — переименованная корневая')
        warnings = self.notifications(kernel, 'snapshots.id_renamed', SEVERITY_WARNING)
        self.assertEqual(len(warnings), 3)
        self.assertEqual(self.texts_of(kernel, new_root), ['чужое'])


class RoomFromSnapshotTest(_MergeMixin, SnapshotsAsyncContractCase):
    async def test_subtree_lands_under_new_emitter(self):
        kernel = self.make_snapshot_kernel()
        room_id, root_id = self.room(kernel)
        with as_activity('tester', root_id, room_id):
            agent_id = self.agent(kernel, room_id)                 # эмиттер — корневая: родословная не пуста
        self.add(kernel, root_id, 'внутри')
        self.add(kernel, agent_id, 'агент внутри')
        frame = self.snapshot_i(kernel, rooms=(room_id,))
        host_room, host_root = self.room(kernel)
        host_before = world_view(self.snapshot_i(kernel))[host_root.value]
        with as_module('tester'):
            kernel.activities.kernel_delete_room_long_atomic(room_id)
        materialized = await self.materialize(kernel, frame)
        with as_module('tester'):
            new_room = kernel.snapshots.kernel_create_room_from_snapshot_long_atomic(materialized, None, host_root)
        self.assertEqual(new_room, room_id, 'идентификатор свободен — остался из снимка')
        info = kernel.activities.kernel_get_activity_info_atomic(new_room)
        self.assertEqual((info.emitter_id, info.room_id), (host_root, host_room), 'эмиттер и комната перепривязаны')
        self.assertEqual(self.texts_of(kernel, root_id), ['внутри'])
        self.assertEqual(self.texts_of(kernel, agent_id), ['агент внутри'])
        agent_info = kernel.activities.kernel_get_activity_info_atomic(agent_id)
        self.assertEqual(tuple(card.activity_id for card in agent_info.lineage), (root_id,),
                         'родословная внутри комнаты — как была (арх 020 §6.1: комната внутрь не входит)')
        room_info = kernel.activities.kernel_get_activity_info_atomic(new_room)
        self.assertEqual(tuple(card.activity_id for card in room_info.lineage), (host_root,),
                         'родословная комнаты — заново от нового эмиттера, карточки снимка отброшены')
        self.assertEqual(world_view(self.snapshot_i(kernel))[host_root.value], host_before, 'мир хозяина не тронут')
        running = {str(record.activity_id) for record in kernel.tools.kernel_get_running_tools_atomic()}
        self.assertIn(room_id.value, running, 'ждун комнаты переподвешен')

    async def test_several_top_rooms_are_refused(self):
        kernel = self.make_snapshot_kernel()
        self.room(kernel)
        self.room(kernel)
        frame = self.snapshot_i(kernel)
        host_room, host_root = self.room(kernel)
        materialized = await self.materialize(kernel, frame)
        with self.assertRaises(SnapshotRoomSelectionError):
            with as_module('tester'):
                kernel.snapshots.kernel_create_room_from_snapshot_long_atomic(materialized, None, host_root)
