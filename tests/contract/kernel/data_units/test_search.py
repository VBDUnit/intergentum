# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.7 §3.6: поиск вверх по родословной пропускает мёртвых предков, останавливается на корневой и на границе
комнаты; предикат — только декларативный (callable → ошибка); итеративный поиск — из-под замка запрещён."""
from kernel.activities import MessageNotFoundError, PredicateError
from kernel.atomic import KernelGateError
from kernel.entities.message import MessageSnapshot
from kernel.entities.meta import AREA_GLOBAL
from kernel.entities.predicates import MessagePredicate, SearchOptions
from kernel.events import FORM_SYNC
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module, text_message


class AscendingSearchTest(UnitsContractCase):
    def _mark(self, kernel, activity_id, who, extra=None):
        message = text_message(who)
        with as_module('a'):
            message.meta.set(AREA_GLOBAL, 'who', who)
            if extra:
                for k, v in extra.items():
                    message.meta.set(AREA_GLOBAL, k, v)
            return kernel.activities.kernel_add_message_atomic(activity_id, message)

    def test_predicate_must_be_declarative(self):
        kernel = self.make_units_kernel()
        _, root = self.room(kernel)
        with as_module('a'):
            with self.assertRaises(PredicateError):
                kernel.activities.kernel_find_message_ascending_atomic(root, lambda m: True, SearchOptions())
            with self.assertRaises(PredicateError):
                kernel.activities.kernel_collect_messages_ascending_atomic(root, 'who', SearchOptions())

    def test_search_climbs_lineage_skipping_dead_and_stops_at_root(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        self._mark(kernel, root, 'root', {'type': 'tool'})
        tool_id = self.tool(kernel, root)
        self._mark(kernel, tool_id, 'tool')
        from kernel.entities.activity import AgentActivityParams, RoomLaunchParams
        from tests.contract.kernel.data_units._support import as_activity
        with as_activity('tester', tool_id, room_id):
            grandchild = acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        self._mark(kernel, grandchild, 'grandchild')
        with as_module('a'):
            predicate = MessagePredicate(meta_key='type', meta_value='tool')
            found_in, message = acts.kernel_find_message_ascending_atomic(grandchild, predicate, SearchOptions())
            self.assertEqual(found_in, root)
            self.assertEqual(message.chunks_non_atomic()[0].text, 'root')
            collected = acts.kernel_collect_messages_ascending_atomic(grandchild, MessagePredicate(meta_key='who'),
                                                                      SearchOptions())
            self.assertEqual([m.chunks_non_atomic()[0].text for _, m in collected], ['grandchild', 'tool', 'root'])
            # Родитель умер: его ленты не существует, поиск идёт мимо, родословная внука не меняется.
            acts.kernel_delete_activity_atomic(tool_id)
            collected = acts.kernel_collect_messages_ascending_atomic(grandchild, MessagePredicate(meta_key='who'),
                                                                      SearchOptions())
            self.assertEqual([m.chunks_non_atomic()[0].text for _, m in collected], ['grandchild', 'root'])
            self.assertEqual([card.activity_id for card in acts.kernel_get_activity_info_atomic(grandchild).lineage],
                             [root, tool_id])
            self.assertEqual(acts.kernel_find_live_emitter_atomic(grandchild), root)
            # Опции: пропустить стартовую; не выше непосредственного эмиттера; лимит просмотренных.
            skipped = acts.kernel_collect_messages_ascending_atomic(grandchild, MessagePredicate(meta_key='who'),
                                                                    SearchOptions(skip_start=True))
            self.assertEqual([m.chunks_non_atomic()[0].text for _, m in skipped], ['root'])
            with self.assertRaises(MessageNotFoundError):
                acts.kernel_find_message_ascending_atomic(grandchild, MessagePredicate(meta_key='nothing'),
                                                          SearchOptions())
            snapshots = acts.kernel_collect_messages_ascending_atomic(grandchild, MessagePredicate(meta_key='who'),
                                                                      SearchOptions(snapshot=True))
            self.assertIsInstance(snapshots[0][1], MessageSnapshot)

    def test_search_stops_at_the_room_boundary(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        outer_room, outer_root = self.room(kernel)
        self._mark(kernel, outer_root, 'outer')
        from kernel.entities.activity import AgentActivityParams, RoomLaunchParams
        from tests.contract.kernel.data_units._support import as_activity
        with as_activity('tester', outer_root, outer_room):
            inner_room = acts.kernel_try_create_room_atomic(outer_root, RoomLaunchParams(AgentActivityParams()))
        inner_root = acts.kernel_get_activity_info_atomic(inner_room).root_activity_id
        self._mark(kernel, inner_root, 'inner')
        with as_module('a'):
            collected = acts.kernel_collect_messages_ascending_atomic(inner_root, MessagePredicate(meta_key='who'),
                                                                      SearchOptions())
            self.assertEqual([m.chunks_non_atomic()[0].text for _, m in collected], ['inner'], 'стенка комнаты непроницаема')
            self.assertEqual(acts.kernel_get_activity_info_atomic(inner_root).lineage, (),
                             'корневая начинает родословную с пустой')
            info = acts.kernel_get_activity_info_atomic(inner_room)
            self.assertEqual([card.activity_id for card in info.lineage], [outer_root],
                             'комната как инструментальная активность родительской комнаты — по её правилам')
            self.assertEqual(acts.kernel_find_top_room_atomic(inner_root), (outer_room, outer_root))

    def test_find_by_meta_in_feed_and_in_lineage(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        self._mark(kernel, root, 'r1', {'answer': True})
        self._mark(kernel, root, 'r2', {'answer': False})
        from kernel.entities.activity import AgentActivityParams
        from tests.contract.kernel.data_units._support import as_activity
        with as_activity('tester', root, room_id):
            child = acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        self._mark(kernel, child, 'c1')
        with as_module('a'):
            found = acts.kernel_find_messages_atomic(root, 'answer')
            self.assertEqual([m.chunks_non_atomic()[0].text for _, m in found], ['r2', 'r1'], 'задом наперёд по умолчанию')
            found = acts.kernel_find_messages_atomic(root, 'ANSWER', True, backwards=False)
            self.assertEqual([m.chunks_non_atomic()[0].text for _, m in found], ['r1'])
            found = acts.kernel_find_in_lineage_atomic(child, 'who', 'R1')
            self.assertEqual([m.chunks_non_atomic()[0].text for _, m in found], ['r1'], 'строки сравниваются без регистра')

    def test_iterative_search_is_refused_under_the_lock(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        for i in range(5):
            self._mark(kernel, root, f'm{i}')
        with as_module('a'):
            found = acts.kernel_find_messages_iterative_non_atomic(root, MessagePredicate(meta_key='who'), batch=2)
            self.assertEqual(len(found), 5)
        caught = []

        def handler(payload):
            try:
                acts.kernel_find_messages_iterative_non_atomic(root, MessagePredicate(meta_key='who'))
            except KernelGateError as error:
                caught.append(error)
        with as_module('w'):
            kernel.events.kernel_subscribe_atomic('after_kernel_add_message_atomic', handler, FORM_SYNC)
        self._mark(kernel, root, 'trigger')
        self.assertEqual(len(caught), 1, 'из синхронного обработчика итеративный поиск запрещён гейтом')
