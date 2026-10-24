# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Живые объекты (плашка п.3; арх 000 «живые объекты»; вердикт 1.7): модуль работает с активностью, сообщением,
чанком и метой напрямую; методы объектов — делегаты в операции ядра: тот же результат и те же события, что
у функций `kernel_*` по идентификаторам; имена методов носят класс операции постфиксом; лента — живой вид
`activity.feed` (ТЗ `TZ_kernel_cas` §2), хранилище ленты наружу не отдаётся."""
import inspect

from kernel.activities import REPLACE_ALL, RootActivityError
from kernel.entities.activity import (AgentActivity, AgentActivityParams, RoomActivity, ToolActivity,
                                      ToolLaunchParams)
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.entities.predicates import MessagePredicate, SearchOptions
from tests.contract.kernel.data_units._support import (UnitsContractCase, _ensure_tool, as_activity, as_module,
                                                       text_message)


class LiveActivityTest(UnitsContractCase):
    def test_activity_is_a_live_object_of_its_kind_and_the_feed_stays_inside(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        room = acts.kernel_get_activity_atomic(room_id)
        self.assertIsInstance(room, RoomActivity)
        self.assertIsInstance(room, ToolActivity)
        agent = room.root_activity_atomic()
        self.assertIsInstance(agent, AgentActivity)
        self.assertIs(agent, acts.kernel_get_activity_atomic(root), 'живой объект, не копия')
        self.assertFalse(hasattr(agent, 'tool_name'), 'у агентной нет полей инструментальной')
        self.assertEqual((room.tool_name, room.root_id), (None, root))
        self.assertTrue(agent.is_root)
        from kernel.entities.feed import Feed, FeedView
        self.assertIsInstance(agent.feed, FeedView, 'лента — живой вид, привязанный к активности')
        self.assertFalse(isinstance(agent.feed, Feed), 'хранилище ленты наружу не отдаётся')
        for name in ('get_feed', 'feed_non_atomic'):
            self.assertFalse(hasattr(agent, name))
        with self.assertRaises(AttributeError):
            agent.room_id = None

    def test_public_methods_carry_the_operation_class_in_their_names(self):
        kernel = self.make_units_kernel()
        room_id, root = self.room(kernel)
        agent = kernel.activities.kernel_get_activity_atomic(root)
        message = text_message('x')
        for obj in (agent, message, TextChunk('t')):
            for name in dir(type(obj)):
                member = getattr(type(obj), name)
                if name.startswith('_') or not inspect.isroutine(member):
                    continue                # свойства и константы класса — не операции
                if getattr(member, '__module__', '') not in ('kernel.entities.chunks', 'kernel.entities.message',
                                                              'kernel.entities.activity'):
                    continue                # механика поколений базовых классов (005) — не операции сущности
                self.assertTrue(name.endswith(('_atomic', '_non_atomic', '_async', '_long_atomic')),
                                f'{type(obj).__name__}.{name} без класса операции в имени')

    def test_object_path_equals_id_path_and_emits_the_same_events(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        room = acts.kernel_get_activity_atomic(room_id)
        agent = room.root_activity_atomic()
        added, changed, removed = [], [], []
        self.subscribe(kernel, 'after_kernel_add_message_atomic', lambda p: added.append(p))
        self.subscribe(kernel, 'after_kernel_append_chunk_atomic', lambda p: changed.append(p))
        self.subscribe(kernel, 'after_kernel_remove_message_atomic', lambda p: removed.append(p))
        with as_module('a'):
            first = agent.feed.add_message_atomic(text_message('1'))
            second = acts.kernel_add_message_atomic(root, text_message('2'))
            self.assertEqual([p.message_id for p in added], [first, second])
            self.assertEqual(agent.feed.length_atomic(), 2)
            self.assertEqual([m.chunks_non_atomic()[0].text for m in agent.feed.messages_non_atomic()], ['1', '2'])
            live = agent.feed.get_message_atomic(first)
            self.assertEqual(live.activity_id, root)
            live.append_chunk_atomic(TextChunk('a'))
            acts.kernel_append_chunk_atomic(root, first, TextChunk('b'))
            self.assertEqual([c.text for c in live.chunks_non_atomic()], ['1', 'a', 'b'])
            self.assertEqual([p.message_id for p in changed], [first, first])
            self.assertEqual(changed[0].activity_id, changed[1].activity_id)
            live.meta.set(AREA_GLOBAL, 'k', 1)
            self.assertEqual(agent.feed.find_messages_atomic('k'), ((first, live),))
            live.replace_content_atomic(text_message('R'), REPLACE_ALL)
            self.assertEqual(live.chunks_non_atomic()[0].text, 'R')
            live.remove_atomic()
            self.assertTrue(live.is_deleted)
            self.assertIsNone(live.activity_id)
            self.assertEqual([p.message_id for p in removed], [first])
            self.assertEqual(agent.feed.length_atomic(), 1)
            # Комната и корневая — одна лента: методы обоих объектов видят одно.
            self.assertEqual(room.feed.length_atomic(), 1)
            self.assertEqual(room.feed.snapshot_non_atomic().messages[0].id, second)

    def test_activity_methods_for_lineage_children_and_deletion(self):
        kernel = self.make_units_kernel()
        acts = kernel.activities
        room_id, root = self.room(kernel)
        agent = acts.kernel_get_activity_atomic(root)
        _ensure_tool(kernel, 'create_agent', (), 'tester')
        tool_id = agent.create_tool_activity_atomic(ToolLaunchParams('create_agent'))
        tool = acts.kernel_get_activity_atomic(tool_id)
        with as_activity('tester', tool_id, room_id):
            child_id = acts.kernel_get_activity_atomic(room_id).create_agent_activity_atomic(AgentActivityParams())
        child = acts.kernel_get_activity_atomic(child_id)
        self.assertEqual(agent.children_atomic(), (tool_id,))
        self.assertEqual(tool.children_atomic(), (child_id,))
        with as_module('tester'):
            tool.delete_atomic()
        self.assertFalse(tool.exists_atomic())
        self.assertTrue(child.exists_atomic())
        self.assertEqual(child.live_emitter_atomic(), root)
        self.assertEqual(child.top_room_atomic(), (room_id, root))
        self.assertEqual([card.activity_id for card in child.lineage], [root, tool_id])
        with as_module('tester'):
            agent.feed.add_message_atomic(text_message('task'))
            self.assertEqual(child.find_message_ascending_atomic(MessagePredicate(kind='non_empty'),
                                                                 SearchOptions(skip_start=True))[0], root)
            with self.assertRaises(RootActivityError):
                agent.delete_atomic()
            nested_id = acts.kernel_create_agent_room_atomic(room_id, AgentActivityParams())
            nested = acts.kernel_get_activity_atomic(nested_id)
            self.assertIsInstance(nested, RoomActivity)
            nested.delete_room_long_atomic()
            self.assertFalse(nested.exists_atomic())
            self.assertEqual(agent.info_atomic().generation, agent.feed.generation_atomic())
