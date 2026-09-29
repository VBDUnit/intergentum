# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.7 §3.7 + комнаты (реестровая часть, вердикт при открытии захода): реестр — единственная точка правды;
создание/удаление — события; дети переживают родителя; комната и корневая делят одну ленту; защита корневой;
снос поддерева; первое сообщение инструментальной активности пишет ядро; печать вызова тула."""
from kernel.activities import (ActivityNotFoundError, KernelActivityManager,
                               RootActivityError)
from kernel.entities.activity import (AGENT, ROOM, TOOL, AgentActivityParams, RoomLaunchParams, AgentCard, ToolCard, ToolLaunchParams)
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import AgentActivityId, ChunkId, RoomId, ToolActivityId, new_identifier_with_custom_tail
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.events import EventVetoedError, HandlerResult
from tests.contract.kernel.data_units._support import UnitsContractCase, as_activity, as_module


class RegistryTest(UnitsContractCase):
    def test_manager_is_a_subsystem_started_after_blocks(self):
        kernel = self.make_units_kernel()
        self.assertIsInstance(kernel.activities, KernelActivityManager)
        order = kernel.start_order()
        self.assertLess(order.index('blocks'), order.index('activities'))
        self.assertLess(order.index('events'), order.index('activities'))
        self.assert_no_warnings(kernel)

    def test_create_and_delete_emit_events_and_registry_is_the_truth(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        created, deleted = [], []
        self.subscribe(kernel, 'after_kernel_create_agent_activity_atomic', lambda p: created.append(p))
        self.subscribe(kernel, 'after_kernel_delete_activity_atomic', lambda p: deleted.append(p))
        room_id, root = self.room(kernel)
        agent = self.agent(kernel, room_id)
        self.assertIsInstance(agent, AgentActivityId)
        self.assertTrue(acts.kernel_activity_exists_atomic(agent))
        self.assertEqual(created[-1].activity_id, agent)
        info = acts.kernel_get_activity_info_atomic(agent)
        self.assertEqual((info.kind, info.room_id, info.emitter_id), (AGENT, room_id, None))
        self.assertFalse(info.is_root)
        with as_module('tester'):
            acts.kernel_delete_activity_atomic(agent)
        self.assertFalse(acts.kernel_activity_exists_atomic(agent))
        self.assertEqual(deleted[-1].activity_id, agent)
        with self.assertRaises(ActivityNotFoundError):
            acts.kernel_get_activity_info_atomic(agent)
        with self.assertRaises(ActivityNotFoundError):
            acts.kernel_delete_activity_atomic(agent)

    def test_veto_before_create_means_nothing_created(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, _ = self.room(kernel)
        self.subscribe(kernel, 'before_kernel_create_agent_activity_atomic', lambda p: HandlerResult.veto('нет'))
        with as_module('tester'):
            with self.assertRaises(EventVetoedError):
                acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        self.assertEqual(acts.kernel_get_child_activities_atomic(room_id), (acts.kernel_get_activity_info_atomic(room_id).root_activity_id,))

    def test_children_outlive_the_parent_and_lineage_keeps_the_dead(self):
        """Агент → тул create_agent → внук; тул умер: у агента нет ребёнка, есть внук; в родословной внука три карточки."""
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        tool_id = self.tool(kernel, root, 'create_agent')
        with as_activity('tester', tool_id, room_id):
            grandchild = acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams())
        self.assertEqual(acts.kernel_get_emitter_atomic(grandchild), tool_id)
        self.assertEqual(acts.kernel_get_child_activities_atomic(root), (tool_id,))
        with as_module('tester'):
            acts.kernel_delete_activity_atomic(tool_id)
        self.assertTrue(acts.kernel_activity_exists_atomic(grandchild), 'дети продолжают жить')
        self.assertEqual(acts.kernel_get_child_activities_atomic(root), ())
        lineage = acts.kernel_get_activity_info_atomic(grandchild).lineage
        self.assertEqual(lineage, (AgentCard(root, room_id), ToolCard(tool_id, room_id, 'create_agent')))
        self.assertFalse(hasattr(lineage[0], 'tool_name'), 'у агентной карточки поля «тул» нет')
        self.assertEqual((lineage[0].kind, lineage[1].kind), (AGENT, TOOL))
        self.assertEqual(acts.kernel_get_emitter_atomic(grandchild), tool_id, 'эмиттер — факт рождения, не живость')
        self.assertEqual(acts.kernel_find_live_emitter_atomic(grandchild), root)
        with self.assertRaises(AttributeError):
            lineage[1].tool_name = 'x'

    def test_agent_meta_is_reachable_by_id_and_activity_generation_ticks(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        with as_module('inference'):
            agent = acts.kernel_create_agent_activity_atomic(room_id, AgentActivityParams(
                meta=((AREA_GLOBAL, 'inference.target_model', 'x'), (AREA_SEMILOCAL, 'inference.state', 'new'))))
            meta = acts.kernel_get_activity_meta_atomic(agent)
            self.assertEqual(meta.get(AREA_GLOBAL, 'inference.target_model'), 'x')
            self.assertEqual(sorted(k.name for k in meta.keys()), ['inference.state', 'inference.target_model'])
        with as_module('other'):
            with self.assertRaises(Exception):
                meta.set(AREA_SEMILOCAL, 'inference.state', 'hacked')


class RoomTest(UnitsContractCase):
    def test_room_and_root_share_one_feed_object(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        self.assertIsInstance(room_id, RoomId)
        info_room = acts.kernel_get_activity_info_atomic(room_id)
        info_root = acts.kernel_get_activity_info_atomic(root)
        self.assertEqual((info_room.kind, info_room.tool_name, info_room.emitter_id), (ROOM, 'agent_room', None))
        self.assertEqual(info_room.root_activity_id, root)
        self.assertTrue(info_root.is_root)
        self.assertEqual((info_root.emitter_id, info_root.room_id), (room_id, room_id))
        self.assertIs(acts._feed_of(room_id), acts._feed_of(root), 'буквально один объект')
        self.add(kernel, room_id, 'снаружи')
        self.add(kernel, root, 'изнутри')
        self.assertEqual([m.chunks_non_atomic()[0].text for m in acts.kernel_get_feed_messages_non_atomic(root) if m.author != room_id],
                         ['снаружи', 'изнутри'])
        self.assertEqual(acts.kernel_get_feed_length_atomic(room_id), 3, 'первое сообщение комнаты + два')

    def test_root_may_be_a_tool_and_gets_the_first_message_from_the_kernel(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel, ToolLaunchParams('summarize', (('path', '/tmp/a'), ('depth', '2'))))
        self.assertIsInstance(root, ToolActivityId)
        info = acts.kernel_get_activity_info_atomic(root)
        self.assertEqual((info.kind, info.tool_name, info.tool_owner), (TOOL, 'summarize', 'tester'))
        messages = acts.kernel_get_feed_messages_non_atomic(root)
        self.assertEqual(len(messages), 2, 'гарантия ядра: первое сообщение комнаты, затем первое сообщение корневой')
        self.assertEqual((messages[0].author, messages[1].author), (room_id, root))
        text = messages[1].chunks_non_atomic()[0].text
        self.assertIn('summarize', text)
        self.assertIn('path', text)
        self.assertNotIn('начинает', text)
        bare = self.tool(kernel, root, 'noop')
        bare_text = acts.kernel_get_feed_messages_non_atomic(bare)[0].chunks_non_atomic()[0].text
        self.assertTrue(bare_text.startswith('# ') and 'noop' in bare_text and '\n' not in bare_text,
                        'без аргументов — одна строка-комментарий с именем тула')
        chunk = TextChunk('payload', identifier=new_identifier_with_custom_tail(ChunkId, 'input'))
        with_chunks = self.tool(kernel, root, 'read', (('files', (chunk,)),))
        first = acts.kernel_get_feed_messages_non_atomic(with_chunks)[0]
        self.assertIs(first.chunks_non_atomic()[1], chunk, 'чанковые аргументы — по ссылке')
        self.assertIn('input.txt', first.chunks_non_atomic()[0].text, 'в тексте — видимая форма')

    def test_root_cannot_be_deleted_as_an_ordinary_activity_and_room_cannot_be_a_root(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        with as_module('tester'):
            with self.assertRaises(RootActivityError) as caught:
                acts.kernel_delete_activity_atomic(root)
            self.assertIn('kernel_delete_room_long_atomic', str(caught.exception))
            with self.assertRaises(RootActivityError):
                acts.kernel_delete_activity_atomic(room_id)
        self.assertTrue(acts.kernel_activity_exists_atomic(root))
        from kernel.activities import IsolationNotSupportedError
        with as_module('tester'), self.assertRaises(IsolationNotSupportedError):
            acts.kernel_create_room_activity_atomic(None, 'agent_room', RoomLaunchParams(AgentActivityParams(),
                                                                                       isolation='process'))

    def test_delete_room_is_post_order_with_events_and_takes_nested_rooms(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        child = self.agent(kernel, room_id)
        tool_id = self.tool(kernel, child)
        nested, _ = self.room(kernel, emitter=child)
        nested_root = acts.kernel_get_activity_info_atomic(nested).root_activity_id
        deleted = []
        self.subscribe(kernel, 'before_kernel_delete_activity_atomic', lambda p: deleted.append(p.activity_id))
        with as_module('tester'):
            acts.kernel_delete_room_long_atomic(room_id)
        for aid in (room_id, root, child, tool_id, nested, nested_root):
            self.assertFalse(acts.kernel_activity_exists_atomic(aid))
        self.assertEqual(deleted[-1], room_id, 'комната — последней')
        self.assertLess(deleted.index(nested_root), deleted.index(nested), 'кончики ветвей раньше корня')
        self.assertLess(deleted.index(tool_id), deleted.index(child))
        self.assertLess(deleted.index(nested), deleted.index(child))
        self.assertLess(deleted.index(root), deleted.index(room_id))
        self.assertEqual(len(deleted), 6, 'на каждой активности — своё событие «перед удалением»')

    def test_veto_on_delete_is_not_a_thing(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        agent = self.agent(kernel, room_id)
        self.subscribe(kernel, 'before_kernel_delete_activity_atomic', lambda p: HandlerResult.veto('нет'))
        with as_module('tester'):
            acts.kernel_delete_activity_atomic(agent)
        self.assertFalse(acts.kernel_activity_exists_atomic(agent))
        self.assertTrue(self.notifications(kernel, 'activities.veto_ignored', 'WARNING'))


class ToolCallPrintTest(UnitsContractCase):
    def test_single_door_prints_the_canonical_call_and_puts_meta_in_the_same_operation(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        _, root = self.room(kernel)
        seen = []
        self.subscribe(kernel, 'after_kernel_add_tool_call_message_atomic', lambda p: seen.append(p))
        chunk = TextChunk('x', identifier=new_identifier_with_custom_tail(ChunkId, 'a'))
        with as_module('universal_access'):
            mid = acts.kernel_add_tool_call_message_atomic(root, 'download', {'url': 'http://h/x', 'files': (chunk,)},
                                                           ((AREA_GLOBAL, 'export', ('network',)),))
            message = acts.kernel_get_message_atomic(root, mid)
            self.assertEqual(message.meta.get(AREA_GLOBAL, 'export'), ('network',))
        text = message.chunks_non_atomic()[0].text
        self.assertTrue(text.startswith('tool: download\n'), text)
        self.assertIn('url: http://h/x', text)
        self.assertIn('files: a.txt', text)
        self.assertEqual(seen[0].message_id, mid)
        with as_module('x'):
            with self.assertRaises(ValueError):
                acts.kernel_add_tool_call_message_atomic(root, 'kernel_anything', {})
