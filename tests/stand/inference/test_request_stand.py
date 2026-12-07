# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сборка запроса на стенде (ТЗ 2.2 §2.7; арх инференса §7.1–§7.2 канона v26.55): авторство, скрытые, системные,
права → объявления тулов (имя из YAML права, аргументы из реестра), «тул недоступен» — в поток, правило пар «нативная
пара — когда полная, иначе текст», рассуждения вырезаются, бинарные вложения — по полному ID, префикс запроса стабилен.

Ленту теста собирают под `inference.disable` (скоуп держателя — тест), затем снимают его и будят агента репликой
собеседника: запрос — один, по всей ленте."""
from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from tests._support.frames import as_activity
from tests.stand.inference._support import A, InferenceStandCase, TESTER, as_module

TYPE = 'type'


class _FeedBuilder(InferenceStandCase):
    def quiet_agent(self):
        agent = self.agent()
        with as_module(TESTER):
            self.acts.kernel_get_activity_atomic(agent).meta.set(AREA_GLOBAL, 'inference.disable', 1)
        return agent

    async def wake(self, agent, text='go'):
        with as_module(TESTER):
            self.acts.kernel_get_activity_atomic(agent).meta.delete(AREA_GLOBAL, 'inference.disable')
        self.add(agent, text)
        await self.settle(agent)
        return self.request()

    def assistant(self, agent, *chunks):
        """Реплика агента, как её положил бы инференс: чанки с метой полей от имени модуля инференса."""
        built = []
        for field, text, extra in chunks:
            chunk = TextChunk(text)
            with as_module('inference'):
                chunk.meta.set(AREA_SEMILOCAL, 'inference.field', field)
                for key, value in extra.items():
                    chunk.meta.set(AREA_SEMILOCAL, key, value)
            built.append(chunk)
        return self.add(agent, chunks=built, author=agent)

    def call_text(self, name, arguments):
        return self.kernel.kernel_generate_tool_call_text_atomic(name, arguments)

    def native(self, call_id, name='read_file', arguments=None, stamp='dummy/dummy-model'):
        return ('tool_calls', self.call_text(name, arguments or {'path': '/a'}),
                {'inference.call_id': call_id, 'inference.provider_stamp': stamp})


class AuthorshipTest(_FeedBuilder):
    async def test_world_agent_hidden_system_and_override(self):
        agent = self.quiet_agent()
        self.add(agent, 'u1')
        self.add(agent, 'a1', author=agent)
        self.add(agent, 'secret', meta=((AREA_GLOBAL, 'inference.hidden', True),))
        self.add(agent, 'rule one', meta=((AREA_GLOBAL, TYPE, 'system'),))
        self.add(agent, 'as assistant', meta=((AREA_GLOBAL, 'inference.author_override', 'assistant'),))
        request = await self.wake(agent, 'u2')
        self.assertEqual([(m['role'], m['content']) for m in request['messages']],
                         [('user', 'u1'), ('assistant', 'a1'), ('assistant', 'as assistant'), ('user', 'u2')])
        self.assertIn('rule one', request['system'])
        self.assertNotIn('secret', repr(request))

    async def test_binary_chunk_exposes_a_copyable_attachment_id(self):
        agent = self.quiet_agent()
        binary = self.acts.kernel_create_binary_chunk_from_bytes_atomic(b'\x89PNG\r\n\x1a\n' + bytes(32),
                                                                    type_hint='image/png', extension='png')
        self.add(agent, chunks=(TextChunk('look at'), binary))
        from modules.inference.build import view
        snapshot = self.acts.kernel_get_feed_snapshot_non_atomic(agent, light=True)
        self.assertIn('attachment id=' + binary.attachment_reference, view.plain_text(snapshot.messages[-1]).splitlines())
        request = await self.wake(agent)
        content = request['messages'][0]['content']
        self.assertIn('look at', content)
        self.assertIn('attachment id=' + binary.attachment_reference, content.splitlines())
        self.assertIn(f"You are agent {agent.value}.", request['system'])


class SavedSourceTest(_FeedBuilder):
    def make_snapshot_kernel(self, **overrides):
        return super().make_snapshot_kernel(block_header_size=4096, **overrides)

    def put_original(self, agent, data):
        chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
            data, extension='bin', identifier=new_identifier_with_custom_tail(ChunkId, 'sample'))
        source = self.add(agent, chunks=(chunk,))
        return chunk, {'source': source.value, 'chunk': chunk.id.value, 'name': chunk.visible_name}

    def add_summary(self, agent, ref):
        summary = TextChunk('shortened view')
        with as_module('compress'):
            summary.meta.set(AREA_SEMILOCAL, 'compress.original_attachment', ref)
        self.add(agent, chunks=(summary,))

    async def test_saved_original_beats_a_closer_namesake(self):
        parent = self.quiet_agent()
        original, ref = self.put_original(parent, b'original')
        with as_activity(TESTER, parent, self.room_id):
            agent = self.acts.kernel_create_agent_activity_atomic(
                self.room_id, AgentActivityParams(meta=((AREA_GLOBAL, 'inference.disable', 1),)))
        other, _ = self.put_original(agent, b'other')
        self.assertEqual(original.visible_name, other.visible_name)
        self.add_summary(agent, ref)
        request = await self.wake(agent)
        summary = next(m['content'] for m in request['messages'] if 'shortened view' in m['content'])
        self.assertIn('[Saved source attachment]\nattachment id=' + original.attachment_reference, summary)
        self.assertNotIn(other.attachment_reference, summary)
        reference = next(line.removeprefix('attachment id=') for line in summary.splitlines()
                         if line.startswith('attachment id='))
        received = self.acts.kernel_resolve_binary_chunk_atomic(agent, reference).chunk
        self.assertEqual(received.try_read_all(), b'original')

    async def test_saved_source_checks_lineage_and_provenance(self):
        agent = self.quiet_agent()
        sibling = self.quiet_agent()
        _, ref = self.put_original(sibling, b'outside')
        _, local_ref = self.put_original(agent, b'inside')
        for link in (ref, dict(local_ref, source=ref['source']), {'available': False}):
            self.add_summary(agent, link)
        request = await self.wake(agent)
        summaries = [m['content'] for m in request['messages'] if 'shortened view' in m['content']]
        self.assertEqual(len(summaries), 3)
        for text in summaries:
            self.assertIn('[Saved source attachment unavailable.]', text)
            self.assertNotIn('attachment id=', text)


    async def test_saved_id_with_case_collision_is_unavailable(self):
        agent = self.quiet_agent()
        head = ChunkId.generate().value
        originals = [self.acts.kernel_create_binary_chunk_from_bytes_atomic(
            data, extension='bin', identifier=ChunkId(head + '__' + suffix))
            for data, suffix in ((b'first', 'QUFB'), (b'second', 'QUFb'))]
        source = self.add(agent, chunks=tuple(originals))
        first = originals[0]
        self.add_summary(agent, {'source': source.value, 'chunk': first.id.value, 'name': first.visible_name})
        request = await self.wake(agent)
        summary = next(m['content'] for m in request['messages'] if 'shortened view' in m['content'])
        self.assertIn('[Saved source attachment unavailable.]', summary)
        self.assertNotIn('attachment id=', summary)


class ToolsDeclarationTest(_FeedBuilder):
    """Права читает распознаватель (`recognizer_parse_right`; решение 22.10): здесь его нет — тулы модели не
    объявляются (вызвать их всё равно некому), WARNING один раз на жизнь модуля. С распознавателем — сценарий
    `scenario_rights.py` (свой интерпретатор: копия пакета распознавателя в процессе тестов одна)."""
    async def test_without_recognizer_no_tools_are_declared_and_one_warning(self):
        self.register_tool('read_file', arguments=(A('path'),))
        agent = self.quiet_agent()
        self.add(agent, 'tool: read_file\ndescription: Reads a file from disk.', meta=((AREA_GLOBAL, TYPE, 'tool'),))
        request = await self.wake(agent)
        self.assertNotIn('tools', request)
        self.assertNotIn('read_file', request['system'])
        self.add(agent, 'again')
        await self.settle(agent, 2)
        self.assertNotIn('tools', self.request())
        self.assertEqual(len(self.notifications(self.kernel, 'inference.recognizer_unavailable')), 1)


class PairsTest(_FeedBuilder):
    def setUp(self):
        super().setUp()

    async def _tool_author(self):
        self.register_tool('instant')
        return self.launch(self.root, 'instant')

    async def test_a_complete_native_pair_is_sent_natively(self):
        author = await self._tool_author()
        agent = self.quiet_agent()
        self.add(agent, 'read it')
        self.assistant(agent, ('content', 'Reading.', {}), self.native('c1'))
        self.put_slot(agent, author, tool='read_file', call_id='c1', chunks=(TextChunk('file body'),))
        request = await self.wake(agent, 'thanks')
        messages = request['messages']
        self.assertEqual(messages[1], {'role': 'assistant', 'content': 'Reading.',
                                       'tool_calls': [{'id': 'c1', 'name': 'read_file', 'arguments': {'path': '/a'}}]})
        self.assertEqual(messages[2], {'role': 'tool', 'tool_call_id': 'c1', 'content': 'file body'})

    async def test_originals_are_transparent_to_native_pairs(self):
        author = await self._tool_author()
        agent = self.quiet_agent()
        self.add(agent, 'read it')
        self.assistant(agent, self.native('c1'))
        archive = Message((TextChunk('original payload'),))
        with as_module('compress'):
            archive.meta.set(AREA_SEMILOCAL, 'compress.old_chunks', True)
            archive.meta.set(AREA_GLOBAL, 'inference.hidden', True)
            self.acts.kernel_add_message_atomic(agent, archive)
        self.put_slot(agent, author, tool='read_file', call_id='c1', chunks=(TextChunk('compressed body'),))
        request = await self.wake(agent, 'thanks')
        self.assertEqual(request['messages'][2],
                         {'role': 'tool', 'tool_call_id': 'c1', 'content': 'compressed body'})
        self.assertNotIn('original payload', repr(request))
        self.assertEqual(request['system'].count('Original attachments preserved'), 1)

    async def test_a_refused_native_call_carries_the_error_flag(self):
        agent = self.quiet_agent()
        self.add(agent, 'read it')
        self.assistant(agent, self.native('c2'))
        self.put_slot(agent, agent, tool='read_file', call_id='c2', chunks=(TextChunk('no right'),), refused=True)
        request = await self.wake(agent)
        self.assertEqual(request['messages'][2], {'role': 'tool', 'tool_call_id': 'c2', 'content': 'no right',
                                                  'is_error': True})

    async def test_an_incomplete_pair_is_text(self):
        author = await self._tool_author()
        agent = self.quiet_agent()
        self.add(agent, 'two calls')
        self.assistant(agent, self.native('c3'), self.native('c4', arguments={'path': '/b'}))
        self.put_slot(agent, author, tool='read_file', call_id='c3', args='path=/a', chunks=(TextChunk('only one'),))
        request = await self.wake(agent)
        messages = request['messages']
        self.assertEqual(messages[1]['role'], 'assistant')
        self.assertNotIn('tool_calls', messages[1])
        self.assertIn(self.call_text('read_file', {'path': '/b'}), messages[1]['content'])
        self.assertEqual(messages[2]['role'], 'user')
        self.assertTrue(messages[2]['content'].startswith('[result of tool read_file (path=/a)]'))
        self.assertTrue(messages[2]['content'].endswith('only one'))

    async def test_a_text_call_result_is_text(self):
        author = await self._tool_author()
        agent = self.quiet_agent()
        self.add(agent, 'call')
        self.assistant(agent, ('content', 'tool: read_file\npath: /a', {}))
        self.put_slot(agent, author, tool='read_file', chunks=(TextChunk('body'),))
        request = await self.wake(agent)
        self.assertEqual(request['messages'][2]['role'], 'user')
        self.assertEqual(request['messages'][2]['content'], '[result of tool read_file]\nbody')

    async def test_a_foreign_stamp_reformats_the_id_deterministically(self):
        author = await self._tool_author()
        agent = self.quiet_agent()
        self.add(agent, 'read')
        self.assistant(agent, self.native('toolu_abc', stamp='other/model-x'))
        self.put_slot(agent, author, tool='read_file', call_id='toolu_abc', chunks=(TextChunk('x'),))
        request = await self.wake(agent)
        call_id = request['messages'][1]['tool_calls'][0]['id']
        self.assertNotEqual(call_id, 'toolu_abc', 'чужой штамп — идентификатор под правила диалекта')
        self.assertEqual(request['messages'][2]['tool_call_id'], call_id)
        self.add(agent, 'again')
        await self.settle(agent, 2)
        self.assertEqual(self.request()['messages'][1]['tool_calls'][0]['id'], call_id, 'переформатирование детерминировано')

    async def test_rendering_stops_at_the_first_unfilled_slot(self):
        agent = self.quiet_agent()
        self.add(agent, 'before')
        tool = await self._tool_author()
        self.put_slot(agent, tool, tool='instant')
        self.add(agent, 'after')
        with as_module(TESTER):
            self.acts.kernel_get_activity_atomic(agent).meta.delete(AREA_GLOBAL, 'inference.disable')
        self.add(agent, 'more')
        await self.quiet()
        self.assertEqual(self.requests, [], 'незаполненный слот выше — генерации нет')


class HistoryTest(_FeedBuilder):
    async def test_thinking_of_past_turns_is_cut(self):
        agent = self.quiet_agent()
        self.add(agent, 'q')
        self.assistant(agent, ('thinking', 'private thoughts', {'inference.signature': 's'}), ('content', 'answer', {}))
        request = await self.wake(agent)
        self.assertEqual(request['messages'][1], {'role': 'assistant', 'content': 'answer'})
        self.assertNotIn('private thoughts', repr(request))

    async def test_the_prefix_is_stable_between_requests(self):
        self.register_tool('read_file', arguments=(A('path'),))
        agent = self.quiet_agent()
        self.add(agent, 'tool: read_file', meta=((AREA_GLOBAL, TYPE, 'tool'),))
        first = await self.wake(agent, 'one')
        self.add(agent, 'two')
        await self.settle(agent, 2)
        second = self.request()
        self.assertEqual(first.get('tools'), second.get('tools'))
        self.assertEqual(first['system'], second['system'])
        self.assertEqual(second['messages'][:len(first['messages'])], first['messages'], 'префикс — байт в байт')


class FromLineTest(_FeedBuilder):
    """Подпись отправителя (ТЗ контракта вызова §3.1, схема владельца 03.11): реплика `user` с автором — не самим
    агентом — начинается строкой «From: <id>» / «От: <id>» на языке системы; `inference.from` на сообщении — подпись
    вместо автора (пересылка, распознаватель); `inference.hide_from` на сообщении или на авторе — без подписи (окно:
    пишет человек). Ответы тулов — со своим префиксом, без подписи. Сообщения в лентах не меняются."""

    def other(self):
        return self.agent()

    def contents(self, request):
        return [(m['role'], m['content']) for m in request['messages']]

    async def test_letter_from_another_agent_is_signed(self):
        agent = self.quiet_agent()
        sender = self.other()
        self.add(agent, 'привет', author=sender)
        request = await self.wake(agent, 'u2')
        self.assertEqual(self.contents(request)[0], ('user', f'From: {sender.value}\nпривет'))
        self.assertEqual(self.contents(request)[-1], ('user', 'u2'), 'без автора — без подписи')

    async def test_own_message_and_hidden_sender_are_not_signed(self):
        agent = self.quiet_agent()
        human = self.other()
        with as_module(TESTER):
            self.acts.kernel_get_activity_atomic(human).meta.set(AREA_GLOBAL, 'inference.hide_from', True)
        self.add(agent, 'from the human', author=human)
        self.add(agent, 'flag on the message', author=self.other(),
                 meta=((AREA_GLOBAL, 'inference.hide_from', True),))
        self.add(agent, 'mine', author=agent)
        request = await self.wake(agent, 'u2')
        self.assertEqual(self.contents(request)[:3], [('user', 'from the human'), ('user', 'flag on the message'),
                                                      ('assistant', 'mine')])

    async def test_label_on_the_message_wins_over_the_author(self):
        agent = self.quiet_agent()
        self.add(agent, 'ответ субагента', author=self.other(),
                 meta=((AREA_GLOBAL, 'inference.from', 'agent_lark_0320174728_l73_damp_spar'),))
        self.add(agent, 'замечание', meta=((AREA_GLOBAL, 'inference.from', 'tool-call parser'),
                                           (AREA_GLOBAL, 'inference.author_override', 'user')))
        request = await self.wake(agent, 'u2')
        self.assertEqual(self.contents(request)[:2], [
            ('user', 'From: agent_lark_0320174728_l73_damp_spar\nответ субагента'),
            ('user', 'From: tool-call parser\nзамечание')])

    async def test_old_remark_by_the_agent_itself_is_not_signed(self):
        """Реплики распознавателя до 03.11 — от имени самого агента с подменой роли: в старых лентах и снимках."""
        agent = self.quiet_agent()
        self.add(agent, 'старое замечание', author=agent, meta=((AREA_GLOBAL, 'inference.author_override', 'user'),))
        request = await self.wake(agent, 'u2')
        self.assertEqual(self.contents(request)[0], ('user', 'старое замечание'))

    async def test_message_in_the_feed_is_not_changed(self):
        agent = self.quiet_agent()
        sender = self.other()
        message_id = self.add(agent, 'привет', author=sender)
        await self.wake(agent, 'u2')
        kept = [m for m in self.acts.kernel_get_feed_snapshot_non_atomic(agent).messages if m.id == message_id]
        self.assertEqual(''.join(chunk.text for chunk in kept[0].chunks), 'привет')


class FromLineRussianTest(FromLineTest):
    """Язык системы — русский: подпись «От:», префикс ответа тула — по-русски (ТЗ контракта вызова §3.1, §3.5)."""
    KERNEL_LANGUAGE = 'ru'

    async def test_letter_from_another_agent_is_signed(self):
        agent = self.quiet_agent()
        sender = self.other()
        self.add(agent, 'привет', author=sender)
        request = await self.wake(agent, 'u2')
        self.assertEqual(self.contents(request)[0], ('user', f'От: {sender.value}\nпривет'))

    async def test_label_on_the_message_wins_over_the_author(self):
        agent = self.quiet_agent()
        self.add(agent, 'ответ', author=self.other(), meta=((AREA_GLOBAL, 'inference.from', 'agent_x'),))
        request = await self.wake(agent, 'u2')
        self.assertEqual(self.contents(request)[0], ('user', 'От: agent_x\nответ'))
