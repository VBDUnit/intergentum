# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.10 §3 п.2, п.3, п.4, п.8, п.14: обвязка исполнения, функция-проверка при запуске, первое сообщение,
печать вызова, пер-туловая тройка (арх 020 §1–§2; арх 044 §5а; приложение §3, §6, §10)."""
import asyncio

from kernel.action_context import current_frame
from kernel.entities.activity import ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from kernel.lib import strict_yaml
from kernel.tools import (NotInToolBodyError, SECRET_PLACEHOLDER, ToolArgumentsError, ToolDisabledError,
                          ToolNotFoundError)
from tests.contract.kernel.tools_manager._support import (keep, A, TOOL_FINISHED, ToolsAsyncContractCase,
                                                          as_module)


class HarnessTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.room_id, self.root = self.room(self.kernel)

    async def test_body_runs_in_its_own_frame_and_gets_its_live_activity(self):
        seen = {}

        async def body(path, limit=None):
            frame = current_frame()
            activity = self.kernel.tools.kernel_get_current_activity_atomic()
            seen.update(kind=frame.kind, module=frame.module, activity=activity, tool=frame.entity,
                        current=self.kernel.tools.kernel_find_current_tool_atomic(), path=path, limit=limit)
            return 'read:' + path

        self.register(self.kernel, 'read_file', body, (A('path'), A('limit', optional=True)), module='files')
        payload = await self.run_tool(self.kernel, self.root, 'read_file', (('path', '/srv/a'),))
        self.assertEqual((seen['kind'], seen['module'], seen['tool'], seen['current']),
                         ('tool_body', 'files', 'read_file', 'read_file'))
        self.assertEqual(seen['activity'].id, payload.activity_id)
        self.assertEqual(seen['activity'].tool_name, 'read_file')
        self.assertEqual(seen['activity'].arguments, (('path', '/srv/a'),))
        self.assertEqual((seen['path'], seen['limit']), ('/srv/a', None), 'неуказанный опциональный не передаётся')
        self.assertEqual(payload.outcome, 'result')
        self.assertEqual(payload.tool_name, 'read_file')
        with self.assertRaises(NotInToolBodyError):
            self.kernel.tools.kernel_get_current_activity_atomic()
        self.assertIsNone(self.kernel.tools.kernel_find_current_tool_atomic())

    async def test_return_writes_the_final_message_and_void_writes_nothing(self):
        feeds = {}

        async def result(**kwargs):
            activity = self.kernel.tools.kernel_get_current_activity_atomic()
            activity.add_message_atomic(Message((TextChunk('progress'),)))
            feeds['before'] = activity.feed_length_atomic()
            return 'final answer'

        async def void(**kwargs):
            return None

        self.register(self.kernel, 'result', result)
        self.register(self.kernel, 'void', void)
        texts = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: texts.__setitem__(p.tool_name, self.texts(self.kernel, p.activity_id)))
        payload = await self.run_tool(self.kernel, self.root, 'result')
        self.assertEqual(payload.outcome, 'result')
        self.assertEqual(feeds['before'], 2)
        self.assertEqual(texts['result'][-1], 'final answer', 'финальное сообщение записано до события')
        payload = await self.run_tool(self.kernel, self.root, 'void')
        self.assertEqual(payload.outcome, 'void')
        self.assertEqual(len(texts['void']), 1, 'void: только первое сообщение с аргументами')

    async def test_exception_becomes_an_error_message_and_a_notification(self):
        async def broken(**kwargs):
            raise ValueError('file not found: /x')

        self.register(self.kernel, 'broken', broken, module='files')
        texts = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: keep(texts, 'feed', self.texts(self.kernel, p.activity_id)))
        payload = await self.run_tool(self.kernel, self.root, 'broken')
        self.assertEqual(payload.outcome, 'error')
        self.assertIn('file not found: /x', payload.error_text)
        self.assertIn('file not found: /x', texts['feed'][-1])
        notes = self.notifications(self.kernel, code='errors.reported')       # доклад воронки 080 (заход 1.16)
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0].severity, 'ERROR')
        self.assertEqual(notes[0].payload['kind'], 'tool_body_error')
        self.assertIn('broken', notes[0].payload['where'])
        self.assertEqual(notes[0].payload['culprit'], 'files')

    async def test_result_forms(self):
        chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            b'\x89PNG', type_hint='image/png', extension='png')

        async def as_chunks(**kwargs):
            return (TextChunk('a'), chunk)

        async def as_message(**kwargs):
            return Message((TextChunk('m'),))

        async def bad(**kwargs):
            return 42

        for name, body in (('as_chunks', as_chunks), ('as_message', as_message), ('bad', bad)):
            self.register(self.kernel, name, body)
        texts = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: texts.__setitem__(p.tool_name, self.texts(self.kernel, p.activity_id)))
        self.assertEqual((await self.run_tool(self.kernel, self.root, 'as_chunks')).outcome, 'result')
        self.assertEqual(texts['as_chunks'][-1], 'a')
        self.assertEqual((await self.run_tool(self.kernel, self.root, 'as_message')).outcome, 'result')
        self.assertEqual(texts['as_message'][-1], 'm')
        self.assertEqual((await self.run_tool(self.kernel, self.root, 'bad')).outcome, 'error')

    def test_creation_is_refused_for_unknown_disabled_or_malformed_calls(self):
        self.register(self.kernel, 'read_file', arguments=(A('path'), A('limit', optional=True)))
        with self.assertRaises(ToolNotFoundError):
            self.launch(self.kernel, self.root, 'nope')
        with self.assertRaises(ToolArgumentsError):
            self.launch(self.kernel, self.root, 'read_file', (('path', '/a'), ('extra', 'x')))
        with self.assertRaises(ToolArgumentsError):
            self.launch(self.kernel, self.root, 'read_file', (('limit', '1'),))
        with self.assertRaises(ToolArgumentsError):
            self.launch(self.kernel, self.root, 'read_file', (('path', (TextChunk('x'),)),))
        with as_module('tester'):
            self.kernel.tools.kernel_set_tool_enabled_atomic('read_file', False)
        with self.assertRaises(ToolDisabledError):
            self.launch(self.kernel, self.root, 'read_file', (('path', '/a'),))
        self.assertEqual(self.kernel.activities.kernel_get_child_activities_atomic(self.root), ())

    async def test_alias_call_records_the_canonical_name(self):
        async def body(**kwargs):
            return None

        self.register(self.kernel, 'read_file', body, aliases=('cat',))
        payload = await self.run_tool(self.kernel, self.root, 'cat')
        self.assertEqual(payload.tool_name, 'read_file')

    async def test_running_tools_registry(self):
        gate = []

        async def waiting(**kwargs):
            while not gate:
                await self.wait_for(lambda: gate, 0.05)

        self.register(self.kernel, 'waiting', waiting, module='m')
        activity_id = self.launch(self.kernel, self.root, 'waiting')
        await self.wait_for(lambda: any(r.stage == 'running' and r.tool_name == 'waiting'
                                        for r in self.kernel.tools.kernel_get_running_tools_atomic()))
        running = [r for r in self.kernel.tools.kernel_get_running_tools_atomic() if r.tool_name is not None]
        self.assertEqual([(r.activity_id, r.tool_name, r.owner, r.room_id) for r in running],
                         [(activity_id, 'waiting', 'm', self.room_id)])
        gate.append(True)
        await self.wait_gone(self.kernel, activity_id)
        self.assertEqual([r for r in self.kernel.tools.kernel_get_running_tools_atomic() if r.tool_name is not None], [])


class LaunchCheckTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.room_id, self.root = self.room(self.kernel)
        self.calls = []

        async def body(**kwargs):
            self.calls.append('body')
            return 'ok'

        self.register(self.kernel, 'guarded', body)

    async def test_true_runs_the_body_and_false_does_not(self):
        async def allow():
            self.calls.append('check')
            return True

        payload = await self.run_tool(self.kernel, self.root, 'guarded', launch_check=allow)
        self.assertEqual((self.calls, payload.outcome), (['check', 'body'], 'result'))
        self.calls.clear()

        async def deny():
            self.calls.append('check')
            activity = self.kernel.tools.kernel_get_current_activity_atomic()
            activity.add_message_atomic(Message((TextChunk('argument path is not allowed here'),)))
            return False

        texts = {}
        self.subscribe(self.kernel, TOOL_FINISHED, lambda p: keep(texts, 'feed', self.texts(self.kernel, p.activity_id)))
        payload = await self.run_tool(self.kernel, self.root, 'guarded', launch_check=deny)
        self.assertEqual((self.calls, payload.outcome), (['check'], 'error'))
        self.assertIn('argument path is not allowed here', texts['feed'][-2])
        self.assertIn('launch', texts['feed'][-1].casefold())

    async def test_exception_in_check_is_an_error_and_body_is_not_called(self):
        async def failing():
            raise RuntimeError('rights snapshot lost')

        payload = await self.run_tool(self.kernel, self.root, 'guarded', launch_check=failing)
        self.assertEqual((self.calls, payload.outcome), ([], 'error'))
        self.assertIn('rights snapshot lost', payload.error_text)

    def test_launch_check_is_recorded_on_the_activity(self):
        async def allow():
            return True

        with self.assertRaises(TypeError):
            ToolLaunchParams('guarded', launch_check=lambda: True)            # только корутина-функция
        with_check = self.launch(self.kernel, self.root, 'guarded', launch_check=allow)
        without = self.launch(self.kernel, self.root, 'guarded')
        acts = self.kernel.activities
        self.assertTrue(acts.kernel_get_activity_atomic(with_check).launch_checked)
        self.assertFalse(acts.kernel_get_activity_atomic(without).launch_checked)


class FirstMessageTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.room_id, self.root = self.room(self.kernel)

    def first(self, activity_id):
        return self.kernel.activities.kernel_get_feed_snapshot_non_atomic(activity_id).messages[0]

    def test_first_message_is_a_strict_yaml_document_with_header_and_footer(self):
        self.register(self.kernel, 'write_file', arguments=(A('path'), A('content')))
        activity_id = self.launch(self.kernel, self.root, 'write_file',
                                  (('path', 'C:\\Users\\x\\notes.txt'), ('content', 'line one\nline "two"')))
        message = self.first(activity_id)
        self.assertEqual(message.author, activity_id, 'от имени самой активности')
        text = message.chunks[0].text
        lines = text.split('\n')
        self.assertTrue(lines[0].startswith('# '), 'вводная строка — комментарий')
        self.assertIn('write_file', lines[0])
        self.assertTrue(lines[-1].startswith('# '), 'завершающая строка — комментарий')
        documents = strict_yaml.loads(text)
        self.assertEqual(documents, [{'path': 'C:\\Users\\x\\notes.txt', 'content': 'line one\nline "two"'}])

    def test_no_arguments_is_a_single_comment_line(self):
        self.register(self.kernel, 'list_tools')
        text = self.first(self.launch(self.kernel, self.root, 'list_tools')).chunks[0].text
        self.assertEqual(len(text.split('\n')), 1)
        self.assertTrue(text.startswith('# '))
        self.assertEqual(strict_yaml.loads(text), [])

    def test_attachments_follow_their_name_line_as_chunks(self):
        image = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            b'\x89PNG\r\n', type_hint='image/png', extension='png',
            identifier=new_identifier_with_custom_tail(ChunkId, 'cat'))
        self.register(self.kernel, 'brightness', arguments=(A('image', 'chunks'), A('percent')))
        activity_id = self.launch(self.kernel, self.root, 'brightness', (('image', (image,)), ('percent', '110%')))
        message = self.first(activity_id)
        chunks = message.chunks
        self.assertEqual(len(chunks), 3, 'текст до вложения, чанк, текст после')
        head, attached, tail = chunks
        self.assertIs(attached, image, 'тот же объект чанка, по ссылке')
        self.assertIn(image.visible_name, head.text.split('\n')[-1])
        self.assertIn('image/png', head.text.split('\n')[-1])
        self.assertTrue(tail.text.startswith('percent: 110%'))
        documents = strict_yaml.loads(head.text + '\n' + tail.text)
        self.assertEqual(documents, [{'image': image.visible_name, 'percent': '110%'}])

    async def test_secret_argument_is_masked_in_the_feed_but_real_for_the_body(self):
        seen = {}

        async def login(user, password):
            seen.update(user=user, password=password)

        self.register(self.kernel, 'login', login, (A('user'), A('password', secret=True)))
        activity_id = self.launch(self.kernel, self.root, 'login', (('user', 'bob'), ('password', 'hunter2')))
        text = self.first(activity_id).chunks[0].text
        self.assertNotIn('hunter2', text)
        self.assertIn(SECRET_PLACEHOLDER['en'], text)
        record = self.kernel.activities.kernel_get_activity_atomic(activity_id)
        self.assertEqual(dict(record.arguments)['password'], SECRET_PLACEHOLDER['en'], 'в записи — заглушка')
        await self.wait_gone(self.kernel, activity_id)
        self.assertEqual(seen, {'user': 'bob', 'password': 'hunter2'})

    def test_module_addition_after_the_footer_does_not_break_the_first_document(self):
        self.register(self.kernel, 'read_file', arguments=(A('path'),))
        activity_id = self.launch(self.kernel, self.root, 'read_file', (('path', '/srv/a'),))
        message = self.first(activity_id)
        with as_module('recognizer'):
            self.kernel.activities.kernel_append_chunk_atomic(
                activity_id, message.id, TextChunk('\n---\nrecognizer.checks:\n  path: |\n    assert = "str.starts_with"\n'))
        text = ''.join(c.text for c in self.first(activity_id).chunks)
        documents = strict_yaml.loads(text)
        self.assertEqual(documents[0], {'path': '/srv/a'})
        self.assertEqual(list(documents[1]), ['recognizer.checks'])


class PrintCallTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        self.room_id, self.root = self.room(self.kernel)

    def test_print_is_canonical_and_keeps_secrets(self):
        self.register(self.kernel, 'login', arguments=(A('user'), A('password', secret=True)))
        acts = self.kernel.activities
        with as_module('caller'):
            message_id = acts.kernel_add_tool_call_message_atomic(self.root, 'login', {'user': 'bob', 'password': 'pw'})
        message = acts.kernel_get_message_atomic(self.root, message_id)
        text = message.chunks_non_atomic()[0].text
        self.assertEqual(strict_yaml.loads(text), [{'tool': 'login', 'user': 'bob', 'password': 'pw'}],
                         'секреты в печати не заглушаются: заглушает распознаватель, разобрав вызов (вердикт Р7 20.10)')
        self.assertIsNone(message.author, 'автор — из контекста (у модуля без активности — нет)')
        with as_module('caller'):
            message_id = acts.kernel_add_tool_call_message_atomic(self.root, 'unknown_tool', {'x': '1'})
        text = acts.kernel_get_message_atomic(self.root, message_id).chunks_non_atomic()[0].text
        self.assertEqual(text.rstrip('\n').split('\n'), ['tool: unknown_tool', 'x: 1'],
                         'незарегистрированный — как есть; аргументы пишутся нетипизированно (по схеме — текст)')

    async def test_the_kernel_does_not_create_activities_from_printed_calls(self):
        self.register(self.kernel, 'x')
        with as_module('caller'):
            self.kernel.activities.kernel_add_tool_call_message_atomic(self.root, 'x', {})
        await asyncio.sleep(0.02)
        self.assertEqual(self.kernel.activities.kernel_get_child_activities_atomic(self.root), ())


class PerToolTripleTest(ToolsAsyncContractCase):
    async def test_timeout_counters_name_executions_with_timeout(self):
        kernel = self.make_tools_kernel()
        self.register(kernel, 'x')
        self.register(kernel, 'timed', default_timeout=60)
        room_id, root = self.room(kernel)
        self.assertEqual(kernel.tools.timeout_counters(), ())
        held = self.launch(kernel, root, 'timed')
        await self.wait_for(lambda: len(kernel.tools.kernel_get_running_tools_atomic()) >= 2)
        counters = dict(kernel.tools.timeout_counters())
        self.assertEqual(set(counters), {held}, 'счётчики — только у исполнений с ненулевым таймаутом')
