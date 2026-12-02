# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui: утверждение `user_confirmed` (арх gui §11, v26.187; решения владельца 09.11) и ответ `ask_user`
только из окна.

Проверяемые тулы — `set_attention` и `create_agent_room` с функцией-проверкой, которая, как распознаватель, гоняет дерево с
`user_confirmed` асинхронно до тела. Вопрос — дочерний `ask_user` проверяемого; отвечает окно командой
`send_message` (как кнопка вида). Проверяется: «да» → тело запущено; «нет» и непонятный ответ → отказ с причиной
словами; агент ответить за человека не может; окна нет → отказ сразу; два узла одного вызова — один вопрос; снос
проверяемого — вопрос уходит сам; снос вопроса — отказ «снят»; разбор ответов по наборам слов."""
import importlib
import unittest
from pathlib import Path

from kernel.entities.activity import ToolLaunchParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.lib.strict_yaml import loads
from kernel.rules import CheckContext
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED
from tests.stand.gui._support import MODULE, as_module
from tests.stand.gui.test_tool_views_stand import ToolViewsCase

ONE = 'assert = "gui.user_confirmed"'
TWO = '''assert = "bool.all"

[[inners]]
assert = "gui.user_confirmed"

[[inners]]
assert = "gui.user_confirmed"
'''


class ConfirmCase(ToolViewsCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.verdicts = []
        self.ask_module = importlib.import_module(f'modules.{MODULE}.tools.ask_user')
        self.confirm_module = importlib.import_module(f'modules.{MODULE}.assertions.user_confirmed')
        self.saved_quanta = (self.ask_module.QUANTUM_S, self.confirm_module.QUANTUM_S)
        self.ask_module.QUANTUM_S = self.confirm_module.QUANTUM_S = 0.2

    async def asyncTearDown(self):
        self.ask_module.QUANTUM_S, self.confirm_module.QUANTUM_S = self.saved_quanta
        await super().asyncTearDown()

    def launch_check(self, argument, source=ONE):
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(source, 'toml')

        async def check():
            verdict = await self.kernel.rules.kernel_check_assertion_tree_async(tree, argument, CheckContext())
            self.verdicts.append(verdict)
            return verdict is True

        return check

    def checked(self, source=ONE):
        """`set_attention` от агента с проверкой аргумента перед запуском."""
        check = self.launch_check('false', source)
        with as_module('tester'):
            return self.kernel.activities.kernel_create_tool_activity_atomic(
                self.agent_id, ToolLaunchParams('set_attention', (('blink', 'false'),), launch_check=check))

    def asks_of(self, emitter_id):
        out = []
        for activity_id in self.kernel.activities.kernel_get_activities_of_tool_atomic('ask_user'):
            if self.kernel.activities.kernel_get_activity_info_atomic(activity_id).emitter_id == emitter_id:
                out.append(activity_id)
        return out

    async def question(self, checked_id):
        """Дождаться дочернего `ask_user` с вопросом в ленте."""
        self.assertTrue(await self.wait_for(lambda: len(self.asks_of(checked_id)) == 1, 5), 'вопрос родился')
        ask = self.asks_of(checked_id)[0]
        self.assertTrue(await self.wait_for(lambda: self.ask_meta(ask) is not None, 5), 'вопрос лёг в ленту')
        return ask

    async def answer(self, ask, text):
        result = await self.result_of('send_message', activity=ask.value, chunks=[{'kind': 'text', 'text': text}])
        self.assertEqual(result['status'], 'done', result)

    async def verdict(self):
        self.assertTrue(await self.wait_for(lambda: bool(self.verdicts), 5), 'проверка закончилась')
        return self.verdicts[-1]


class AnswerTest(ConfirmCase):
    async def test_prospective_check_does_not_ask_for_confirmation(self):
        right = Message((TextChunk('tool: set_attention\narguments:\n  blink:\n    constraint: |\n'
                                   '      assert: gui.user_confirmed\n'),), author=self.root)
        with as_module('tester'):
            right.meta.set(AREA_GLOBAL, 'type', 'tool')
            self.kernel.activities.kernel_add_message_atomic(self.agent_id, right)
            result = await self.kernel.modules.kernel_call_module_function_async(
                'recognizer', 'recognizer_check_tool_call_async', self.agent_id, 'set_attention', {'blink': 'false'})
        self.assertEqual((result['checked'], result['allowed'], result['reason']), (False, None, 'not_checked'), result)
        self.assertFalse(self.kernel.activities.kernel_get_activities_of_tool_atomic('ask_user'))

    async def test_yes_runs_the_body(self):
        tool = self.checked()
        ask = await self.question(tool)
        meta = self.ask_meta(ask)
        self.assertIn('set_attention', meta['question'])
        self.assertIn('blink = false', meta['question'])
        self.assertEqual(len(meta['variants']), 2)
        await self.answer(ask, meta['variants'][0])
        self.assertIs(await self.verdict(), True)
        await self.wait_gone(self.kernel, tool)

    async def test_no_and_unclear_are_refusals_in_words(self):
        tool = self.checked()
        ask = await self.question(tool)
        await self.answer(ask, 'Нет!')
        verdict = await self.verdict()
        self.assertIsNot(verdict, True)
        self.assertTrue('не разрешил' in str(verdict) or 'did not allow' in str(verdict), verdict)
        await self.wait_gone(self.kernel, tool)

        tool = self.checked()
        ask = await self.question(tool)
        await self.answer(ask, 'может быть')
        self.assertTrue(await self.wait_for(lambda: len(self.verdicts) == 2, 5))
        self.assertTrue('непонятно' in str(self.verdicts[-1]) or 'unclearly' in str(self.verdicts[-1]),
                        self.verdicts[-1])

    async def test_an_agent_cannot_answer_for_the_human(self):
        tool = self.checked()
        ask = await self.question(tool)
        with as_module('tester'):
            self.kernel.activities.kernel_add_message_atomic(ask, Message((TextChunk('да'),), author=self.agent_id))
        await self.wait_for(lambda: bool(self.verdicts), 1)
        self.assertEqual(self.verdicts, [], 'ответ агента не принят')
        await self.answer(ask, 'да')
        self.assertIs(await self.verdict(), True)

    async def test_two_nodes_of_one_call_ask_once(self):
        tool = self.checked(TWO)
        ask = await self.question(tool)
        await self.answer(ask, 'ok')
        self.assertIs(await self.verdict(), True)
        await self.wait_gone(self.kernel, tool)
        self.assertEqual(self.asks_of(tool), [])


class AgentRoomAnswerTest(ConfirmCase):
    TASK = 'Проверить запуск комнаты'

    async def checked_room(self):
        check = self.launch_check('worker')
        with as_module('tester'):
            room = self.kernel.activities.kernel_create_tool_activity_atomic(
                self.agent_id, ToolLaunchParams('create_agent_room', (('role', 'worker'), ('task', self.TASK),
                                                                     ('isolation', 'local')), launch_check=check))
        root = self.kernel.activities.kernel_get_activity_info_atomic(room).root_activity_id
        ask = await self.question(room)
        self.assertIn('create_agent_room', self.ask_meta(ask)['question'])
        self.assertIn('role = worker', self.ask_meta(ask)['question'])
        self.assertEqual(self.bodies(self.kernel, root), [], 'пока вопрос открыт, корень пуст')
        return room, root, ask

    def roles_of(self, activity_id):
        messages = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(activity_id).messages
        return {self.meta(message).get('role') for message in messages}

    async def test_yes_configures_the_root_and_delivers_the_task(self):
        room, root, ask = await self.checked_room()
        await self.answer(ask, 'Да')
        self.assertIs(await self.verdict(), True)
        self.assertTrue(await self.wait_for(lambda: self.TASK in self.bodies(self.kernel, root), 5))
        self.assertIn('worker', self.roles_of(root))
        self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(room))

    async def test_no_refuses_and_closes_the_unconfigured_room(self):
        room, root, ask = await self.checked_room()
        finished = []

        def record(payload):
            if payload.activity_id == room:
                finished.append((payload.outcome, self.roles_of(room), self.bodies(self.kernel, room)))

        self.subscribe(self.kernel, TOOL_FINISHED, record)
        await self.answer(ask, 'Нет')
        verdict = await self.verdict()
        self.assertTrue('не разрешил' in str(verdict) or 'did not allow' in str(verdict), verdict)
        await self.wait_gone(self.kernel, room)
        self.assertFalse(self.kernel.activities.kernel_activity_exists_atomic(root))
        self.assertEqual(len(finished), 1)
        outcome, roles, bodies = finished[0]
        self.assertEqual(outcome, 'error')
        self.assertNotIn('worker', roles)
        self.assertNotIn(self.TASK, bodies)


class CoderAnswerTest(ConfirmCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        source = Path(ROOT, 'modules', 'roles', '.roles', 'concierge.md').read_text(encoding='utf-8')
        header = loads(source.split('\n---\n', 1)[0][4:])[0]
        grant = next(right for right in header['tools'] if right['tool'] == 'create_agent')
        with as_module('tester'):
            await self.kernel.modules.kernel_call_module_function_async(
                'roles', 'roles_set_tool_grant', self.agent_id, 'create_agent', grant, 'upsert')

    def create(self, **arguments):
        with as_module('tester'):
            text = self.kernel.kernel_generate_tool_call_text_atomic('create_agent', arguments)
            self.kernel.activities.kernel_add_message_atomic(self.agent_id, Message((TextChunk(text),),
                                                                                   author=self.agent_id))

    def activities(self, kind):
        with as_module('tester'):
            found = self.kernel.activities.kernel_get_descendants_atomic(self.agent_id)
        return [activity for activity in found if activity.value.startswith(kind + '_')]

    async def test_coder_is_created_only_after_yes(self):
        task = 'Implement the requested game feature. ' + 'x' * 562
        self.assertEqual(len(task), 600)
        for reply in ('Нет', 'Да'):
            self.create(role='coder', task=task)
            self.assertTrue(await self.wait_for(lambda: len(self.activities('tool')) >= 1, 5))
            tool = self.activities('tool')[0]
            ask = await self.question(tool)
            question = self.ask_meta(ask)['question']
            self.assertIn('role = coder', question)
            self.assertIn('task = ' + task, question)
            self.assertEqual(self.activities('agent'), [])
            await self.answer(ask, reply)
            await self.wait_gone(self.kernel, tool)
            if reply == 'Нет':
                self.assertEqual(self.activities('agent'), [])
        coder, = self.activities('agent')
        self.assertIn(task, self.bodies(self.kernel, coder))

    async def test_coder_needs_a_task_that_fits_in_the_confirmation(self):
        for arguments in ({'role': 'coder'}, {'role': 'coder', 'task': 'x' * 601}):
            self.create(**arguments)
        self.assertTrue(await self.wait_for(
            lambda: sum('launch of tool' in value or 'запуск тула' in value
                        for value in self.bodies(self.kernel, self.agent_id)) >= 2, 5))
        self.assertEqual(self.activities('agent'), [])
        self.assertEqual(self.activities('tool'), [])


class NoOneTest(ConfirmCase):
    async def test_no_window_is_an_immediate_refusal(self):
        server = next(server for _id, server in self.state.SERVERS.snapshot())
        server.broadcaster.has_streams = lambda: False
        try:
            tool = self.checked()
            verdict = await self.verdict()
        finally:
            del server.broadcaster.has_streams
        self.assertTrue('некого' in str(verdict) or 'no one to ask' in str(verdict), verdict)
        self.assertEqual(self.asks_of(tool), [], 'вопрос не рождался')

    async def test_deleting_the_checked_tool_withdraws_the_question(self):
        tool = self.checked()
        ask = await self.question(tool)
        await self.kernel.activities.kernel_delete_activity_async(tool)
        await self.wait_gone(self.kernel, ask)

    async def test_deleting_the_question_is_a_refusal(self):
        tool = self.checked()
        ask = await self.question(tool)
        await self.kernel.activities.kernel_delete_activity_async(ask)
        verdict = await self.verdict()
        self.assertTrue('снят' in str(verdict) or 'withdrawn' in str(verdict), verdict)


class WordsTest(unittest.TestCase):
    def test_yes_no_and_unclear(self):
        answers = importlib.import_module('modules.gui.assertions.answers')
        for text in ('Разрешить', 'да', 'ДА!', 'ok', 'Okay 👍', 'yes, go', '+', '1', 'Ок, давай', 'Allow'):
            self.assertEqual(answers.classify(text), answers.YES, text)
        for text in ('Запретить', 'нет', 'No.', 'не разрешаю', 'not ok', '-', '0', 'Deny', 'неа, стоп'):
            self.assertEqual(answers.classify(text), answers.NO, text)
        for text in ('', 'может быть', 'да нет', 'не знаю', '🤔'):
            self.assertIsNone(answers.classify(text), text)
