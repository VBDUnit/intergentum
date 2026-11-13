# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гуид-проверка повторных вызовов (арх распознавателя v26.40/v26.52, «Гуид-проверка повторных вызовов»; ТЗ
`TZ_loop_guard_12_11` §7): агент, у которого уже были зацикливания (`loop_incidents_count > 0`), второй раз подряд зовёт
тот же тул с теми же аргументами — вызов не исполняется, на его месте вопрос с кодом (`recognizer.confirm_guid` на
ответе). Ответил кодом — следующий такой же вызов исполняется. Повторил вызов, не ответив, — новый вопрос с новым кодом и
стук в модуль зацикливаний (`loop_guard_report_loop`, источник `recognizer_guid_check`). Обычных агентов не мучаем; без
модуля зацикливаний проверка спит.

Механика без состояния: вопрос и код — в ленте, условие — в мете агента."""
import os
import shutil

from kernel.entities.meta import AREA_SEMILOCAL
from tests._support.module_packages import load_modules
from tests._support.waiting import wait_until_async
from tests.base import ROOT
from tests.stand.recognizer._support import MODULE, RecognizerStandCase, as_module, module_set

CALL = '<tool_call>{{"name": "read_file", "arguments": {{"path": "{path}"}}}}</tool_call>'
CONFIRM_KEY = 'recognizer.confirm_guid'
LOOP_GUARD = 'loop_guard'


class GuidCase(RecognizerStandCase):
    COUNT = 1

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.started = []

        async def body(**kwargs):
            self.started.append(kwargs)
            return 'the file is empty'
        self.register_tool('read_file', body)
        self.agent_id = self.agent()
        self.right(self.agent_id, 'read_file')
        if self.COUNT:
            with as_module(LOOP_GUARD):
                self.acts.kernel_find_activity_atomic(self.agent_id).meta.set(AREA_SEMILOCAL, 'loop_incidents_count',
                                                                               self.COUNT)

    def call(self, path='a.txt'):
        self.say(self.agent_id, CALL.format(path=path))

    async def ran(self, count):
        await wait_until_async(lambda: len(self.started) >= count)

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
