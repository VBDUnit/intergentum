# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гуид-проверка повторных вызовов (арх распознавателя v26.40/v26.52, «Гуид-проверка повторных вызовов»; ТЗ
`TZ_loop_guard_12_11` §7): агент, у которого уже были зацикливания (`loop_incidents_count > 0`), второй раз подряд зовёт
тот же тул с теми же аргументами — вызов не исполняется, на его месте вопрос с кодом (`recognizer.confirm_guid` на
ответе). Ответил кодом — следующий такой же вызов исполняется. Повторил вызов, не ответив, — новый вопрос с новым кодом и
стук в модуль зацикливаний (`loop_guard_report_loop`, источник `recognizer_guid_check`). Обычных агентов не мучаем; без
модуля зацикливаний проверка спит.

Механика без состояния: вопрос и код — в ленте, условие — в мете агента."""
import json
import os
import shutil

from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.tools.model import ToolArgument
from tests._support.module_packages import load_modules
from tests._support.waiting import wait_until_async
from tests.base import ROOT
from tests.stand.recognizer._support import A, MODULE, TESTER, RecognizerStandCase, as_module, module_set

CALL = '<tool_call>{{"name": "read_file", "arguments": {{"path": "{path}"}}}}</tool_call>'
CONFIRM_KEY = 'recognizer.confirm_guid'
LOOP_GUARD = 'loop_guard'


class GuidCase(RecognizerStandCase):
    COUNT = 1
    ARGUMENT = A('path')

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.started = []

        async def body(**kwargs):
            self.started.append(kwargs)
            return 'the file is empty'
        self.register_tool('read_file', body, arguments=(self.ARGUMENT,))
        self.agent_id = self.agent()
        self.right(self.agent_id, 'read_file')
        if self.COUNT:
            with as_module(LOOP_GUARD):
                self.acts.kernel_find_activity_atomic(self.agent_id).meta.set(AREA_SEMILOCAL, 'loop_incidents_count',
                                                                               self.COUNT)

    def call(self, path='a.txt'):
        self.say(self.agent_id, CALL.format(path=path))

    async def ran(self, count):
        self.assertTrue(await wait_until_async(lambda: len(self.started) >= count), self.started)

    def questions(self):
        return [m for m in self.feed(self.agent_id) if self.meta_of(m).get(CONFIRM_KEY)]

    def knocks(self):
        return [n for n in self.notifications(self.kernel, 'loop_guard.calibration')
                if 'recognizer_guid_check' in str(n.payload)]


class WithLoopGuardCase(GuidCase):
    TABLE = {MODULE: {'critical': True}, LOOP_GUARD: {'critical': True}}

    def load_modules(self):
        folder = self.tmp_dir('guid-modules-')
        shutil.copytree(os.path.join(module_set(), MODULE), os.path.join(folder, MODULE))
        shutil.copytree(os.path.join(ROOT, 'modules', LOOP_GUARD), os.path.join(folder, LOOP_GUARD),
                        ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        load_modules(self.kernel, folder, self.TABLE)


class RepeatAsksTest(WithLoopGuardCase):
    async def test_optional_empty_attachments_without_constraint_are_an_omitted_argument(self):
        async def body(**kwargs):
            self.started.append(kwargs)
            return 'done'

        self.register_tool('collect_files', body, arguments=(A('files', 'chunks', optional=True), A('label')))
        self.right(self.agent_id, 'collect_files', extra=(
            'arguments:\n  files:\n    description: |-\n      constraint: only prose\n'
            '  label:\n    constraint: |\n      assert: const.true\n'))
        self.say(self.agent_id, 'tool: collect_files\nfiles: |-\n\nlabel: after')
        await self.ran(1)
        self.assertEqual(self.started, [{'label': 'after'}])
        self.say(self.agent_id, 'tool: collect_files\nlabel: after')
        self.assertTrue(await wait_until_async(lambda: bool(self.questions())))
        self.assertEqual(len(self.started), 1)

    async def test_the_second_same_call_is_asked_not_run(self):
        self.call()
        await self.ran(1)
        self.call()
        await wait_until_async(lambda: bool(self.questions()))
        self.assertEqual(len(self.started), 1, 'повтор не исполнен')
        question = self.questions()[0]
        guid = self.meta_of(question)[CONFIRM_KEY]
        self.assertIn(guid, self.text_of(question), 'код — в тексте вопроса')
        self.assertTrue(self.meta_of(question).get('recognizer.refused'))

    async def test_the_code_unlocks_the_repeat(self):
        self.call()
        await self.ran(1)
        self.call()
        await wait_until_async(lambda: bool(self.questions()))
        guid = self.meta_of(self.questions()[0])[CONFIRM_KEY]
        self.say(self.agent_id, f'Confirmed: `{guid.upper()}`. I really need to read it again.')
        self.call()
        await self.ran(2)
        self.assertEqual(len(self.questions()), 1, 'подтверждено — исполнено без нового вопроса')

    async def test_repeating_without_the_code_asks_again_and_knocks(self):
        self.call()
        await self.ran(1)
        self.call()
        await wait_until_async(lambda: len(self.questions()) == 1)
        self.call()
        await wait_until_async(lambda: len(self.questions()) == 2)
        first, second = (self.meta_of(m)[CONFIRM_KEY] for m in self.questions())
        self.assertNotEqual(first, second, 'новый вопрос — новый код')
        await wait_until_async(lambda: bool(self.knocks()))
        self.assertEqual(len(self.started), 1)

    async def test_other_arguments_are_not_a_repeat(self):
        self.call('a.txt')
        await self.ran(1)
        self.call('b.txt')
        await self.ran(2)
        self.assertEqual(self.questions(), [])

    async def test_edits_past_the_preview_run_and_the_exact_repeat_asks(self):
        async def run_python(**arguments):
            self.started.append(arguments)
            return 'done'

        self.register_tool('run_python', run_python, arguments=(A('script'), A('context')))
        self.right(self.agent_id, 'run_python')
        prefix = 'view_layer.update()\n' * 500
        scripts = [prefix + suffix for suffix in ('print(1)', 'print(2)', 'print(2)')]
        calls = [dict(script=script, context=context) for script, context in zip(scripts, ('a', 'a', 'b'), strict=True)]

        def send(arguments):
            body = json.dumps(dict(name='run_python', arguments=arguments))
            self.say(self.agent_id, f'<tool_call>{body}</tool_call>')

        for count, arguments in enumerate(calls, 1):
            send(arguments)
            await self.ran(count)
        previews = [self.meta_of(message)['recognizer.args'] for message in self.feed(self.agent_id)
                    if self.meta_of(message).get('recognizer.tool') == 'run_python']
        self.assertEqual(previews, [('script=' + prefix)[:192]] * 3)
        self.assertEqual(self.started, calls)
        self.assertEqual(self.questions(), [])
        self.assertEqual(self.knocks(), [])

        send(calls[-1])
        await wait_until_async(lambda: len(self.questions()) == 1)
        self.assertEqual(len(self.started), 3)

    async def test_literal_chunks_compare_by_complete_text(self):
        async def collect(files):
            self.started.append(files[0].text)
            return 'received'

        self.register_tool('collect', collect, arguments=(A('files', 'chunks'),))
        self.right(self.agent_id, 'collect')
        for index, suffix in enumerate(('first', 'second', 'second')):
            literal = 'line\n' * 500 + suffix
            call = json.dumps({'name': 'collect', 'arguments': {'files': [literal]}})
            self.say(self.agent_id, f'<tool_call>{call}</tool_call>')
            if index < 2:
                await self.ran(index + 1)
        self.assertEqual(len(self.questions()), 1)
        self.assertEqual(len(self.started), 2)

    async def test_a_previous_preview_without_a_fingerprint_is_not_a_repeat(self):
        self.call()
        await self.ran(1)
        self.say(self.agent_id, 'old result', author=self.root,
                 meta=((AREA_SEMILOCAL, 'recognizer.tool', 'read_file'), (AREA_SEMILOCAL, 'recognizer.args', 'path=a.txt')))
        self.call()
        await self.ran(2)
        self.assertEqual(self.questions(), [])

    async def test_confirmation_does_not_depend_on_the_display_setting(self):
        self.code('state').SETTINGS.answer.answer_meta_args = False
        self.call()
        await self.ran(1)
        self.call()
        await wait_until_async(lambda: len(self.questions()) == 1)
        self.assertEqual(len(self.started), 1)
        self.assertFalse(any('recognizer.args' in self.meta_of(message) for message in self.feed(self.agent_id)))

    async def test_wrapped_call_compares_the_attachment_selected_from_the_feed(self):
        async def wrap(tool):
            self.started.append(dict(tool.arguments)['file'][0].id)
            return 'started'

        self.register_tool('wrap', wrap, arguments=(), wraps_next_call=True)
        self.register_tool('consume', arguments=(A('file', 'chunks'),))
        self.right(self.agent_id, 'wrap')
        self.right(self.agent_id, 'consume')
        call = 'tool: wrap\n---\ntool: consume\nfile: {}'
        identifiers = []
        attachment_message = None
        for count, data in enumerate((b'original', b'corrected'), 1):
            with as_module(TESTER):
                identifier = new_identifier_with_custom_tail(ChunkId, 'report')
                chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(data, identifier=identifier)
                attachment = Message((chunk,), author=self.root)
                if attachment_message is None:
                    attachment_message = self.acts.kernel_add_message_atomic(self.agent_id, attachment)
                else:
                    self.acts.kernel_replace_message_content_atomic(self.agent_id, attachment_message, attachment,
                                                                    'keep_meta')
            identifiers.append(identifier)
            self.say(self.agent_id, call.format(chunk.attachment_reference))
            await self.ran(count)
        self.assertEqual(self.started, identifiers)
        self.assertEqual(self.questions(), [])
        # Другая запись последнего бинарного объекта даёт тот же отпечаток подтверждения.
        reference = f'{identifiers[-1].value}.bin'.swapcase()
        self.say(self.agent_id, call.format(f'attachment id={reference}'))
        await wait_until_async(lambda: len(self.questions()) == 1)
        self.assertEqual(len(self.started), 2)


class SecretRepeatTest(WithLoopGuardCase):
    ARGUMENT = A('path', secret=True)

    async def test_a_changed_secret_runs_and_an_exact_repeat_asks(self):
        self.call('first-secret')
        await self.ran(1)
        self.call('second-secret')
        await self.ran(2)
        self.assertEqual(self.questions(), [])
        self.call('second-secret')
        await wait_until_async(lambda: len(self.questions()) == 1)
        self.assertEqual(len(self.started), 2)
        feed = self.feed(self.agent_id)
        previews = [self.meta_of(message)['recognizer.args'] for message in feed
                    if self.meta_of(message).get('recognizer.tool') == 'read_file']
        self.assertEqual(len(set(previews)), 1)
        for secret in ('first-secret', 'second-secret'):
            self.assertNotIn(secret, repr(previews))
            self.assertFalse(any(secret in self.text_of(message) for message in feed))


class DefaultRepeatTest(WithLoopGuardCase):
    ARGUMENT = ToolArgument('path', 'text', {'ru': 'путь', 'en': 'path'}, optional=True, default='a.txt')

    async def test_omitted_and_explicit_default_are_the_same_call(self):
        self.say(self.agent_id, 'tool: read_file')
        await self.ran(1)
        self.assertEqual(self.started, [{'path': 'a.txt'}])
        self.call()
        await wait_until_async(lambda: len(self.questions()) == 1)
        self.assertEqual(len(self.started), 1)


class OrdinaryAgentTest(WithLoopGuardCase):
    COUNT = 0

    async def test_an_agent_without_loops_is_not_bothered(self):
        self.call()
        await self.ran(1)
        self.call()
        await self.ran(2)
        self.assertEqual(self.questions(), [])


class WithoutLoopGuardTest(GuidCase):
    async def test_the_check_sleeps_without_the_loop_module(self):
        self.call()
        await self.ran(1)
        self.call()
        await self.ran(2)
        self.assertEqual(self.questions(), [])
