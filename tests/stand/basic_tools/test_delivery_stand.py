# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд базовых тулов, часть «доставка» (ТЗ 2.6 часть II §2.3–§2.5, §2.8, §5): общая доставка (автор — вызвавший,
ровно `import=activity`, пара одной операцией, горизонт комнаты, мёртвый адресат); предок по флагам через мёртвого
посредника; потомок; рассылка агентам комнаты; дерево потомков."""
from kernel.entities.chunks import TextChunk
from kernel.entities.activity import AgentActivityParams
from tests.stand.basic_tools._support import TESTER, BasicToolsStandCase, OUTCOME_RESULT, as_activity, as_module

MULTI_ADDED = 'after_kernel_add_multi_messages_atomic'


class DeliveryTest(BasicToolsStandCase):
    async def test_message_is_delivered_from_the_caller_with_exactly_import_meta_in_one_operation(self):
        target = self.agent()
        batches = self.collect(self.kernel, MULTI_ADDED)
        text = await self.ok(self.root, 'send_message', (('target_activity_id', target.value), ('text', 'hello')))
        self.assertIn('delivered to', text)
        delivered = self.delivered(target, 'hello')
        self.assertEqual(len(delivered), 1)
        self.assertEqual(delivered[0].author, self.root, 'автор — вызвавший, не активность тула')
        self.assertEqual(self.meta_of(delivered[0]), {'import': 'activity'})
        self.assertIn(delivered[0].id.value, text)
        self.assertEqual([len(batch.items) for batch in batches], [2], 'сообщение адресату и отметка — одной операцией')

    async def test_chunks_travel_by_reference_next_to_the_text(self):
        target = self.agent()
        chunk = TextChunk('attachment')
        await self.ok(self.root, 'send_message', (('target_activity_id', target.value), ('text', 'see'), ('chunks', (chunk,))))
        texts = [''.join(c.text for c in item.chunks) for item in self.feed(target)]
        self.assertIn('seeattachment', texts)

    async def test_outside_the_room_and_dead_target_are_refused_without_a_trace(self):
        other_room, other_root = self.room(self.kernel)
        gone = self.agent()
        self.delete(gone)
        batches = self.collect(self.kernel, MULTI_ADDED)
        before = len(self.feed(other_root))
        outside = await self.ok(self.root, 'send_message', (('target_activity_id', other_root.value), ('text', 'x')))
        self.assertIn('outside your room', outside)
        dead = await self.ok(self.root, 'send_message', (('target_activity_id', gone.value), ('text', 'x')))
        self.assertIn('no longer exists', dead)
        bad = await self.ok(self.root, 'send_message', (('target_activity_id', 'nonsense'), ('text', 'x')))
        self.assertIn('refused', bad)
        empty = await self.ok(self.root, 'send_message', (('target_activity_id', self.root.value),))
        self.assertIn('text and/or chunks', empty)
        self.assertEqual(len(self.feed(other_root)), before)
        self.assertEqual(batches, [], 'отказ — без единой записи')

    async def test_child_room_is_a_lawful_target_and_the_message_lands_in_its_shared_feed(self):
        with as_module('tester'):
            from kernel.entities.activity import AgentActivityParams
            child_room = self.acts.kernel_create_agent_room_atomic(self.root, AgentActivityParams())
        text = await self.ok(self.root, 'send_message', (('target_activity_id', child_room.value), ('text', 'to room')))
        self.assertIn('delivered to', text)
        self.assertEqual(len(self.delivered(child_room, 'to room')), 1)


class ParentAndDescendantTest(BasicToolsStandCase):
    async def chain(self):
        """Корень → тул `spawner` (умирает) → агент → его тул `waiting` (живой посредник)."""
        spawner = self.start(self.root, 'instant')
        child = self.agent(emitter=spawner)
        await self.wait_gone(self.kernel, spawner)
        return child

    async def test_send_to_parent_skips_the_dead_tool_and_reaches_the_live_agent(self):
        child = await self.chain()
        text = await self.ok(child, 'send_to_parent', (('text', 'report'),))
        self.assertIn('delivered to', text)
        self.assertEqual(len(self.delivered(self.root, 'report')), 1)
        self.assertEqual(self.delivered(self.root, 'report')[0].author, child)

    async def test_flags_choose_the_kind_of_parent(self):
        child = await self.chain()
        holder = self.start(child, 'waiting')
        grandchild = self.agent(emitter=holder)
        agent_text = await self.ok(grandchild, 'send_to_parent_agent', (('text', 'up to agent'),))
        self.assertIn('delivered to', agent_text)
        self.assertEqual(len(self.delivered(child, 'up to agent')), 1, 'живой тул-посредник пропущен: нужен агент')
        tool_text = await self.ok(grandchild, 'send_to_parent_tool', (('text', 'up to tool'),))
        self.assertIn('delivered to', tool_text)
        self.assertEqual(len(self.delivered(holder, 'up to tool')), 1)
        none = await self.ok(grandchild, 'send_to_parent', (('text', 'x'), ('to_agents', 'false'), ('to_tools', 'false')))
        self.assertIn('to_agents or to_tools', none)
        self.open_gate()

    async def test_root_has_no_parent_inside_the_room(self):
        text = await self.ok(self.root, 'send_to_parent', (('text', 'x'),))
        self.assertIn('no parent inside the room', text)

    async def test_send_to_parent_interroom_crosses_the_room_boundary(self):
        """Решение архитектора 23.10: корень вложенной комнаты пишет тому, кто её создал, — `send_to_parent` горизонт
        комнаты не пересекает, `_interroom` — пересекает (в этом мире — по родословной)."""
        with as_activity(TESTER, self.root, self.room_id):
            room = self.acts.kernel_create_agent_room_atomic(self.root, AgentActivityParams())
        nested_root = self.acts.kernel_get_activity_info_atomic(room).root_activity_id
        inside = await self.ok(nested_root, 'send_to_parent', (('text', 'up'),))
        self.assertIn('no parent inside the room', inside)
        text = await self.ok(nested_root, 'send_to_parent_interroom', (('text', 'up and out'),))
        self.assertIn('delivered to', text)
        self.assertEqual(len(self.delivered(self.root, 'up and out')), 1)
        self.assertEqual(self.delivered(self.root, 'up and out')[0].author, nested_root)

    async def test_send_to_parent_interroom_from_the_main_root_has_nowhere_to_go(self):
        text = await self.ok(self.root, 'send_to_parent_interroom', (('text', 'x'),))
        self.assertIn('no suitable live ancestor in this world or above', text)

    async def test_send_to_descendant_requires_the_caller_in_the_lineage(self):
        child = await self.chain()
        stranger = self.agent()
        text = await self.ok(self.root, 'send_to_descendant', (('target_activity_id', child.value), ('text', 'down')))
        self.assertIn('delivered to', text)
        self.assertEqual(len(self.delivered(child, 'down')), 1)
        refused = await self.ok(self.root, 'send_to_descendant', (('target_activity_id', stranger.value), ('text', 'down')))
        self.assertIn('is not your descendant', refused)
        self.assertEqual(self.delivered(stranger, 'down'), [])


class SendToAllTest(BasicToolsStandCase):
    async def test_agents_and_agent_rooms_get_it_tools_and_tool_rooms_do_not(self):
        from kernel.entities.activity import AgentActivityParams, ToolLaunchParams
        via_dead = self.start(self.root, 'instant')
        nephew = self.agent(emitter=via_dead)
        await self.wait_gone(self.kernel, via_dead)
        plain = self.agent()
        holder = self.start(self.root, 'waiting')
        with as_module('tester'):
            agent_room = self.acts.kernel_create_agent_room_atomic(self.root, AgentActivityParams())
            tool_room = self.acts.kernel_create_tool_room_atomic(self.root, ToolLaunchParams('waiting'))
        batches = self.collect(self.kernel, MULTI_ADDED)
        text = await self.ok(self.root, 'send_to_all', (('text', 'all hands'),))
        self.assertIn('delivered to 3 recipient', text)
        for recipient in (nephew, plain, agent_room):
            self.assertEqual(len(self.delivered(recipient, 'all hands')), 1, recipient.value)
        for silent in (self.root, holder, tool_room):
            self.assertEqual(self.delivered(silent, 'all hands'), [], silent.value)
        self.assertEqual([len(batch.items) for batch in batches], [4], 'три адресата и отметка — одной операцией')
        self.open_gate()

    async def test_nobody_is_an_honest_answer(self):
        text = await self.ok(self.root, 'send_to_all', (('text', 'echo'),))
        self.assertIn('nobody to deliver to', text)


class ListDescendantsTest(BasicToolsStandCase):
    async def test_tree_through_a_dead_tool_with_depth_and_room_leaves(self):
        from kernel.entities.activity import AgentActivityParams
        via_dead = self.start(self.root, 'instant')
        child = self.agent(emitter=via_dead)
        await self.wait_gone(self.kernel, via_dead)
        holder = self.start(child, 'waiting')
        grandchild = self.agent(emitter=holder)
        great = self.agent(emitter=grandchild)
        with as_module('tester'):
            room = self.acts.kernel_create_agent_room_atomic(child, AgentActivityParams())
        text = await self.ok(self.root, 'list_descendants', (('max_generations', '3'),))
        lines = text.splitlines()
        self.assertTrue(any(line.lstrip().startswith(child.value) for line in lines), text)
        self.assertTrue(any(holder.value in line and 'waiting' in line for line in lines), text)
        self.assertIn(grandchild.value, text, 'живой тул-посредник — живое звено: внук в третьем поколении')
        self.assertNotIn(great.value, text, 'глубже предела — многоточие')
        self.assertIn('…', text)
        self.assertIn(room.value, text)
        shallow = await self.ok(self.root, 'list_descendants', (('max_generations', '1'),))
        self.assertIn(child.value, shallow)
        self.assertNotIn(holder.value, shallow)
        self.assertIn('…', shallow)
        tools_only = await self.ok(self.root, 'list_descendants', (('agents', 'false'), ('rooms', 'false'),
                                                                   ('max_generations', '5')))
        self.assertIn(holder.value, tools_only)
        self.assertNotIn(child.value, tools_only)
        self.open_gate()

    async def test_no_descendants(self):
        text = await self.ok(self.root, 'list_descendants')
        self.assertIn('no live descendants', text)


class InterroomTest(BasicToolsStandCase):
    """Межкомнатные близнецы в одном мире: адресат в своём мире — доставка сразу (и за границей комнаты); адресата
    нет и других миров нет — честный ответ «ни в одном мире»; обработчики запросов — прямым вызовом с нагрузкой."""

    async def test_interroom_send_delivers_across_rooms_of_its_world_and_tells_when_nobody_has_the_target(self):
        _, other_root = self.room(self.kernel)
        text = await self.ok(self.root, 'send_message_interroom', (('target_activity_id', other_root.value), ('text', 'far')))
        self.assertIn('delivered locally', text)
        self.assertEqual(self.delivered(other_root, 'far')[0].author, self.root)
        gone = self.agent()
        self.delete(gone)
        text = await self.ok(self.root, 'send_message_interroom', (('target_activity_id', gone.value), ('text', 'x')))
        self.assertIn('exists in no world', text)

    async def test_deliver_request_handler_answers_found_or_not(self):
        from modules.basic_tools.handlers import deliver
        target = self.agent()
        payload = {'target': target.value, 'author': self.root.value, 'text': 'from afar', 'chunks': ()}
        reply = await deliver.on_deliver_request(_Request(payload))
        self.assertTrue(reply['found'])
        delivered = self.delivered(target, 'from afar')
        self.assertEqual((len(delivered), delivered[0].author, delivered[0].id.value), (1, self.root, reply['message']))
        self.delete(target)
        self.assertEqual(await deliver.on_deliver_request(_Request(payload)), {'found': False})

    async def test_deliver_all_handler_writes_to_the_agents_of_its_main_room_except_the_author(self):
        from modules.basic_tools.handlers import deliver
        main = self.acts.kernel_get_main_room_atomic()
        plain = self.agent(main)
        author = self.agent(main)
        payload = {'author': author.value, 'text': 'hi', 'chunks': (), 'nested': True}
        reply = await deliver.on_deliver_all_request(_Request(payload))
        self.assertEqual(reply['main_room'], main.value)
        self.assertEqual(len(reply['delivered']), 2, 'всем агентам главной комнаты (корневая стенда и plain), кроме автора')
        self.assertEqual(reply['worlds'], '', 'вложенных удалённых комнат нет — спрашивать некого')
        self.assertEqual(len(self.delivered(plain, 'hi')), 1)
        self.assertEqual(self.delivered(author, 'hi'), [])
        with self.assertRaises(ValueError):
            await deliver.on_deliver_all_request(_Request(dict(payload, nested='yes')))

    async def test_send_to_all_interroom_alone_in_its_world(self):
        from kernel.entities.activity import AgentActivityParams
        with as_module('tester'):
            nested = self.acts.kernel_create_agent_room_atomic(self.root, AgentActivityParams())
        inner = self.agent(nested)
        text = await self.ok(self.root, 'send_to_all_interroom', (('text', 'deep'),))
        self.assertIn('here — 2', text, 'корневая вложенной комнаты (её лента — лента комнаты) и её жилец')
        self.assertEqual(len(self.delivered(inner, 'deep')), 1)
        self.assertIn('no other worlds', text)


class _Request:
    """Запрос слоя запросов, каким его видит обработчик: только нагрузка и срок."""
    def __init__(self, payload, deadline=5):
        self.payload = payload
        self.deadline = deadline
