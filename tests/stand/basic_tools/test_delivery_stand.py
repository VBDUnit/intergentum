# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд базовых тулов, часть «доставка» (ТЗ 2.6 часть II §2.3–§2.5, §2.8, §5): общая доставка (автор — вызвавший,
`import=activity`, пара одной операцией, горизонт комнаты, мёртвый адресат); письмо `send_message` — строка «от:» и
варианты ответа собирает тул, мета `letter` модуля, разбор `basic_tools_read_letter` (решения архитектора 24.10 и
27.10); ближайший живой предок `get_alive_parent_id` по флагам через мёртвого посредника и сквозь комнаты; рассылка
агентам комнаты; дерево потомков."""
from kernel.entities.chunks import TextChunk
from kernel.entities.activity import AgentActivityParams
from tests.stand.basic_tools._support import MODULE, TESTER, BasicToolsStandCase, OUTCOME_RESULT, as_activity, as_module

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
        self.assertEqual(self.meta_of(delivered[0]), {'import': 'activity', 'no_forward': True,
                                                      'letter': {'from': self.root.value,
                                                                                       'variants': [],
                                                                                       'sender_line': False}})
        self.assertIn(delivered[0].id.value, text)
        self.assertEqual([len(batch.items) for batch in batches], [2], 'сообщение адресату и отметка — одной операцией')

    async def test_chunks_travel_by_reference_next_to_the_text(self):
        target = self.agent()
        chunk = TextChunk('attachment')
        await self.ok(self.root, 'send_message', (('target_activity_id', target.value), ('text', 'see'),
                                                 ('chunks', (chunk,)), ('variants', 'ok')))
        letter = [item for item in self.feed(target) if self.letter(item) is not None][-1]
        self.assertEqual(self.letter(letter)['text'], 'see\nattachment')
        self.assertIs(letter.chunks[-1], chunk, 'вложение — по ссылке, после текста письма')
        with as_module(TESTER):
            reply = self.kernel.modules.kernel_call_module_function_atomic(MODULE, 'basic_tools_read_letter', letter,
                                                                           with_chunks=True)
        self.assertEqual(reply['variants'], ['ok'])
        self.assertEqual(reply['chunks'][0].text, 'see')
        self.assertIs(reply['chunks'][1], chunk)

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


class LetterTest(BasicToolsStandCase):
    async def test_the_tool_writes_the_variants_and_no_sender_line(self):
        target = self.agent()
        await self.ok(self.root, 'send_message', (('target_activity_id', target.value), ('text', 'Which one?'),
                                                  ('variants', 'red\n  blue \n\ngreen')))
        message = self.feed(target)[-1]
        lines = self.text_of(message).splitlines()
        self.assertEqual(lines[0], 'Which one?', 'строки «от:» нет: отправителя подписывает инференс по автору (ТЗ '
                                                 'контракта вызова §3.2)')
        self.assertEqual(lines[-4:], ['answer options:', '1. red', '2. blue', '3. green'])
        self.assertEqual(self.letter(message), {'from': self.root.value, 'text': 'Which one?',
                                                'variants': ['red', 'blue', 'green']})

    async def test_a_letter_without_variants_is_exactly_the_text(self):
        target = self.agent()
        await self.ok(self.root, 'send_message', (('target_activity_id', target.value), ('text', 'line one\nline two')))
        message = self.feed(target)[-1]
        self.assertEqual(self.text_of(message), 'line one\nline two')
        self.assertEqual(self.letter(message)['text'], 'line one\nline two', 'разбор не съедает первую строку текста')

    async def test_an_old_letter_with_the_sender_line_is_still_read(self):
        """Письма до 03.11 (в снимках, в лентах) несли первой строкой «от:» — разбор её снимает по мете письма."""
        target = self.agent()
        with as_module(MODULE):
            from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
            from kernel.entities.message import Message
            old = Message((TextChunk(f'from: {self.root.value}\nhi\n\nanswer options:\n1. a'),), author=self.root)
            old.meta.set(AREA_GLOBAL, 'import', 'activity')
            old.meta.set(AREA_SEMILOCAL, 'letter', {'from': self.root.value, 'variants': ['a']})
            self.acts.kernel_add_message_atomic(target, old)
        self.assertEqual(self.letter(self.feed(target)[-1]), {'from': self.root.value, 'text': 'hi', 'variants': ['a']})

    async def test_the_hide_from_flag_of_the_sender_travels_onto_the_letter(self):
        """Отправитель с `inference.hide_from` (окно: пишет человек) — тот же ключ на письме (ТЗ контракта вызова §3.2)."""
        window = self.agent()
        target = self.agent()
        with as_module(TESTER):
            from kernel.entities.meta import AREA_GLOBAL
            self.acts.kernel_find_activity_atomic(window).meta.set(AREA_GLOBAL, 'inference.hide_from', True)
        await self.ok(window, 'send_message', (('target_activity_id', target.value), ('text', 'from the human')))
        await self.ok(self.root, 'send_message', (('target_activity_id', target.value), ('text', 'from the agent')))
        hidden, plain = self.delivered(target, 'from the human')[0], self.delivered(target, 'from the agent')[0]
        self.assertIs(self.meta_of(hidden).get('inference.hide_from'), True)
        self.assertNotIn('inference.hide_from', self.meta_of(plain))

    async def test_the_hide_from_flag_rides_the_interroom_payload(self):
        """Межкомнатная доставка в другом мире не видит активность отправителя — флаг едет в нагрузке запроса."""
        from modules.basic_tools.handlers.deliver import on_deliver_request
        from modules.basic_tools.tools.deliver import deliver_payload
        target = self.agent()
        payload = deliver_payload(target, self.root, 'remote hello', (), (), hidden=True)
        with as_module(MODULE):
            answer = await on_deliver_request(_Request(payload))
        self.assertIs(answer['found'], True)
        self.assertIs(self.meta_of(self.delivered(target, 'remote hello')[0]).get('inference.hide_from'), True)

    async def test_a_broadcast_of_a_hidden_sender_is_hidden_too(self):
        window = self.agent()
        target = self.agent()
        with as_module(TESTER):
            from kernel.entities.meta import AREA_GLOBAL
            self.acts.kernel_find_activity_atomic(window).meta.set(AREA_GLOBAL, 'inference.hide_from', True)
        await self.ok(window, 'send_to_all', (('text', 'to everyone from the human'),))
        delivered = self.delivered(target, 'to everyone from the human')
        self.assertIs(self.meta_of(delivered[0]).get('inference.hide_from'), True)

    async def test_a_text_that_imitates_a_letter_is_not_a_letter(self):
        target = self.agent()
        with as_module(TESTER):
            from kernel.entities.message import Message
            fake = Message((TextChunk(f'from: {self.root.value}\nhi'),), author=self.root)
            self.acts.kernel_add_message_atomic(target, fake)
        self.assertIsNone(self.letter(self.feed(target)[-1]), 'письмо узнают по мете модуля, не по тексту')

    async def test_cancel_wait_and_broadcast_are_not_letters(self):
        target = self.agent()
        await self.ok(self.root, 'send_to_all', (('text', 'to everyone'),))
        self.assertIsNone(self.letter(self.feed(target)[-1]))


class ReceiptTest(BasicToolsStandCase):
    """Квитанция доставки (ТЗ контракта вызова §5): отправитель видит, сколько дошло и чем начинается и кончается."""

    async def test_a_long_letter_shows_its_length_lines_start_and_end(self):
        target = self.agent()
        body = 'Begin of the report. ' + 'x' * 1992 + '\nsecond line\nThe very end of it.'
        text = await self.ok(self.root, 'send_message', (('target_activity_id', target.value), ('text', body)))
        letter = self.text_of(self.feed(target)[-1])
        self.assertEqual(letter, body)
        self.assertIn(f'characters: {len(body)}, lines: 3', text)
        self.assertIn('starts «Begin of the report. xxxxxxxxxxxxxxxxxxx»', text)
        self.assertIn('ends «xxxxxxxx⏎second line⏎The very end of it.»', text)

    async def test_a_short_letter_is_shown_whole_with_its_variants(self):
        target = self.agent()
        text = await self.ok(self.root, 'send_message', (('target_activity_id', target.value), ('text', 'Pick'),
                                                         ('variants', 'a\nb')))
        letter = self.text_of(self.feed(target)[-1])
        self.assertIn(f'characters: {len(letter)}, lines: 5', text)
        self.assertIn('text «Pick⏎⏎answer options:⏎1. a⏎2. b»', text)

    async def test_attachments_are_counted_and_the_interroom_local_answer_has_the_receipt(self):
        _, other_root = self.room(self.kernel)
        with as_module(TESTER):
            picture = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'\x89PNG', extension='png')
        caption = TextChunk('caption')
        text = await self.ok(self.root, 'send_message_interroom', (('target_activity_id', other_root.value),
                                                                   ('text', 'far'), ('chunks', (picture, caption))))
        self.assertIn('delivered locally', text)
        self.assertIn('characters: 11, lines: 2; text «far⏎caption»; attachments: 1', text)
        received = self.feed(other_root)[-1].chunks
        self.assertEqual(received[0].text, 'far')
        self.assertEqual(received[1:], (picture, caption))


class AliveParentTest(BasicToolsStandCase):
    async def chain(self):
        """Корень → тул `spawner` (умирает) → агент."""
        spawner = self.start(self.root, 'instant')
        child = self.agent(emitter=spawner)
        await self.wait_gone(self.kernel, spawner)
        return child

    async def test_skips_the_dead_tool_and_finds_the_live_agent(self):
        child = await self.chain()
        text = await self.ok(child, 'get_alive_parent_id')
        self.assertIn(self.root.value, text)

    async def test_flags_choose_the_kind_of_parent(self):
        child = await self.chain()
        holder = self.start(child, 'waiting')
        grandchild = self.agent(emitter=holder)
        self.assertIn(child.value, await self.ok(grandchild, 'get_alive_parent_id'))
        tool_text = await self.ok(grandchild, 'get_alive_parent_id', (('agents', 'false'), ('tools', 'true')))
        self.assertIn(holder.value, tool_text)
        none = await self.ok(grandchild, 'get_alive_parent_id', (('agents', 'false'), ('tools', 'false')))
        self.assertIn('agents or tools', none)
        self.open_gate()

    async def test_root_has_no_parent_inside_the_room(self):
        self.assertIn('no parent inside the room', await self.ok(self.root, 'get_alive_parent_id'))

    async def test_interroom_crosses_the_room_boundary_in_this_world(self):
        with as_activity(TESTER, self.root, self.room_id):
            room = self.acts.kernel_create_agent_room_atomic(self.root, AgentActivityParams())
        nested_root = self.acts.kernel_get_activity_info_atomic(room).root_activity_id
        self.assertIn('no parent inside the room', await self.ok(nested_root, 'get_alive_parent_id'))
        self.assertIn(self.root.value, await self.ok(nested_root, 'get_alive_parent_id_interroom'))

    async def test_interroom_from_the_main_root_has_nowhere_to_go(self):
        text = await self.ok(self.root, 'get_alive_parent_id_interroom')
        self.assertIn('no suitable live ancestor in this world or above', text)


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
        with as_module(TESTER):
            picture = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'\x89PNG', extension='png')
        parts = (picture, TextChunk('caption'))
        payload = {'target': target.value, 'author': self.root.value, 'text': 'from afar', 'chunks': parts,
                   'variants': ['yes', 'no']}
        with as_module(MODULE):                              # обработчик запроса ядро зовёт от имени модуля
            reply = await deliver.on_deliver_request(_Request(payload))
        self.assertTrue(reply['found'])
        self.assertEqual(self.letter(self.feed(target)[-1])['variants'], ['yes', 'no'], 'письмо собрано и в дальнем мире')
        delivered = self.delivered(target, 'from afar\ncaption')
        self.assertEqual((len(delivered), delivered[0].author, delivered[0].id.value), (1, self.root, reply['message']))
        self.assertEqual(delivered[0].chunks[1:], parts)
        self.delete(target)
        with as_module(MODULE):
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


class NoForwardTest(BasicToolsStandCase):
    """Письма почтовых тулов — `no_forward` (решение владельца 06.11, трасса `clove` §1): письмо, пришедшее агенту
    последним, не становится его «последним словом» при пересылке родителю."""

    async def test_send_message_letter_is_not_forwardable(self):
        target = self.agent()
        await self.ok(self.root, 'send_message', (('target_activity_id', target.value), ('text', 'finish your work')))
        self.assertIs(self.meta_of(self.delivered(target, 'finish your work')[0]).get('no_forward'), True)

    async def test_broadcast_is_not_forwardable(self):
        target = self.agent()
        await self.ok(self.root, 'send_to_all', (('text', 'to everyone'),))
        self.assertIs(self.meta_of(self.delivered(target, 'to everyone')[0]).get('no_forward'), True)

    async def test_interroom_delivery_is_not_forwardable(self):
        from modules.basic_tools.handlers.deliver import on_deliver_request
        from modules.basic_tools.tools.deliver import deliver_payload
        target = self.agent()
        payload = deliver_payload(target, self.root, 'remote hello', (), (), hidden=False)
        with as_module(MODULE):
            answer = await on_deliver_request(_Request(payload))
        self.assertIs(answer['found'], True)
        self.assertIs(self.meta_of(self.delivered(target, 'remote hello')[0]).get('no_forward'), True)


class KinshipAssertionsTest(BasicToolsStandCase):
    """Утверждения родства (письмо сессии ролей 06.11, решение владельца): «родитель-агент / родитель-тул» и «ребёнок-
    агент» — только в своей комнате; «ближайший» — живой и считается той же функцией, что тул `get_alive_parent_id`."""

    PARENT_AGENT = 'activity.is_parent_agent_of_caller'
    PARENT_TOOL = 'activity.is_parent_tool_of_caller'
    NEAREST_AGENT = 'activity.is_nearest_parent_agent_of_caller'
    NEAREST_TOOL = 'activity.is_nearest_parent_tool_of_caller'
    CHILD_AGENT = 'activity.is_child_agent_of_caller'
    NEAREST_CHILD = 'activity.is_nearest_child_agent_of_caller'

    def holds(self, name, argument, caller):
        from kernel.rules import CheckContext
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic({'assert': name}, format='structure')
        return tree.check(argument, CheckContext(caller=caller)) is True

    async def family(self):
        """Корень → тул `holder` (жив) → агент `child` → тул `holder2` (жив) → агент `grand`."""
        holder = self.start(self.root, 'waiting')
        child = self.agent(emitter=holder)
        holder2 = self.start(child, 'waiting')
        grand = self.agent(emitter=holder2)
        return holder, child, holder2, grand

    async def test_caller_identity(self):
        from kernel.rules import AssertionContextError

        holder, child, _, _ = await self.family()
        name = 'activity.is_caller'
        for activity in (self.root, holder, child):
            self.assertTrue(self.holds(name, activity, activity))
            self.assertTrue(self.holds(name, activity.value, activity))
        self.assertFalse(self.holds(name, child.value, holder))
        self.assertFalse(self.holds(name, 'invalid', child))
        with self.assertRaises(AssertionContextError):
            self.holds(name, child.value, None)

    async def test_parent_agent_and_tool_any_generation(self):
        holder, child, holder2, grand = await self.family()
        for parent in (child, self.root):
            self.assertTrue(self.holds(self.PARENT_AGENT, parent.value, grand), parent)
            self.assertFalse(self.holds(self.PARENT_TOOL, parent.value, grand), parent)
        for tool in (holder2, holder):
            self.assertTrue(self.holds(self.PARENT_TOOL, tool.value, grand), tool)
            self.assertFalse(self.holds(self.PARENT_AGENT, tool.value, grand), tool)
        self.assertFalse(self.holds(self.PARENT_AGENT, grand.value, grand), 'сам себе не родитель')
        self.assertFalse(self.holds(self.PARENT_AGENT, grand.value, child), 'потомок — не родитель')
        self.open_gate()

    async def test_nearest_is_exactly_what_get_alive_parent_id_answers(self):
        holder, child, holder2, grand = await self.family()
        for agents, tools, name in (('true', 'false', self.NEAREST_AGENT), ('false', 'true', self.NEAREST_TOOL)):
            text = await self.ok(grand, 'get_alive_parent_id', (('agents', agents), ('tools', tools)))
            for candidate in (self.root, holder, child, holder2):
                self.assertEqual(self.holds(name, candidate.value, grand), candidate.value in text, (name, candidate))
        self.assertTrue(self.holds(self.NEAREST_AGENT, child.value, grand))
        self.assertFalse(self.holds(self.NEAREST_AGENT, self.root.value, grand), 'дед — не ближайший, пока жив отец')
        self.assertTrue(self.holds(self.NEAREST_TOOL, holder2.value, grand))
        self.open_gate()

    async def test_an_orphan_asks_the_grandparent(self):
        spawner = self.start(self.root, 'instant')
        child = self.agent(emitter=spawner)
        await self.wait_gone(self.kernel, spawner)
        holder = self.start(child, 'waiting')
        grand = self.agent(emitter=holder)
        self.delete(child)
        self.assertTrue(self.holds(self.NEAREST_AGENT, self.root.value, grand), 'умер отец — ближайший живой дед')
        self.assertIn(self.root.value, await self.ok(grand, 'get_alive_parent_id'))
        self.open_gate()

    async def test_children_downwards(self):
        holder, child, holder2, grand = await self.family()
        self.assertTrue(self.holds(self.CHILD_AGENT, child.value, self.root))
        self.assertTrue(self.holds(self.CHILD_AGENT, grand.value, self.root), 'любое поколение')
        self.assertTrue(self.holds(self.NEAREST_CHILD, child.value, self.root))
        self.assertFalse(self.holds(self.NEAREST_CHILD, grand.value, self.root), 'внук — не прямой подагент')
        self.assertTrue(self.holds(self.NEAREST_CHILD, grand.value, child))
        self.assertFalse(self.holds(self.CHILD_AGENT, holder.value, self.root), 'тул — не агент-ребёнок')
        self.assertFalse(self.holds(self.CHILD_AGENT, self.root.value, child), 'родитель — не ребёнок')
        self.open_gate()

    async def test_the_room_boundary_is_not_crossed(self):
        from kernel.entities.activity import AgentActivityParams as Params
        with as_activity(TESTER, self.root, self.room_id):
            inner_room = self.acts.kernel_create_agent_room_atomic(self.root, Params())
        inner_root = self.acts.kernel_get_activity_atomic(inner_room).root_id
        for name in (self.PARENT_AGENT, self.NEAREST_AGENT):
            self.assertFalse(self.holds(name, self.root.value, inner_root), name)
        for name in (self.CHILD_AGENT, self.NEAREST_CHILD):
            self.assertFalse(self.holds(name, inner_root.value, self.root), name)
