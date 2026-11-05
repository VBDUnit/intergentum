# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сценарный провайдер — семейство `SCENARIO` (арх инференса §8.3, канон v26.178): на каждый ход агента — эффектор
TyphonLight `processor_any_typhon_code` с кодом скрипта и текстом запроса; ответ — текст реплики, порциями, без актов
генерации. Ошибка — реплика `SCENARIO_ERROR: …` и WARNING `inference.scenario_script_failed`. Стенд подменяет TyphonLight
эффектором с тем же именем (настоящий — в сквозном прогоне модуля smoke)."""
import os

from kernel.entities.chunks import TextChunk
from kernel.multimodal import AsyncSingleShotSession, Field
from kernel.multimodal.effectors import UNIVERSAL_BINARY_AND_TEXT, Processor
from tests.stand.inference._support import InferenceStandCase, TESTER, as_module

EFFECTOR = 'processor_any_typhon_code'
FAILED = 'inference.scenario_script_failed'
SEEN = []


class _Echo(AsyncSingleShotSession):
    async def process(self, input, parameters):
        SEEN.append((input.text, parameters['code']))
        return TextChunk(f'reply #{len(SEEN)}')


class ScenarioCase(InferenceStandCase):
    SCRIPT_TEXT = 'def agent(request):\n    return "hi"\n'
    REGISTER = True

    async def asyncSetUp(self):
        self.script = os.path.join(self.tmp_dir('scenario-'), 'script.ty')
        with open(self.script, 'w', encoding='utf-8') as stream:
            stream.write(self.SCRIPT_TEXT)
        self.PROVIDER = ''
        await super().asyncSetUp()
        SEEN.clear()
        if self.REGISTER:
            with as_module(TESTER):
                self.kernel.multimodal.kernel_register_effector_atomic(Processor(
                    name=EFFECTOR, session=_Echo, parameters=(Field('code', 'str'),), lossy=True,
                    universality=UNIVERSAL_BINARY_AND_TEXT, routable=False, execution='in_process_only', cost=1000,
                    max_duration=60))

    def write_settings(self, script=(), **kwargs):
        kwargs['default'] = 'scn'
        kwargs['providers_extra'] = ('[providers.scn]\nfamily = "SCENARIO"\ndialect = "scenario"\nplacement = "local"\n'
                                     f'default_model = "scenario"\nextra = {{ script = "{self.script}" }}\n')
        return InferenceStandCase.write_settings(script, **kwargs)


class ScenarioTest(ScenarioCase):
    async def test_the_reply_is_the_script_result_without_generation_acts(self):
        agent = self.agent()
        self.add(agent, 'hello there')
        await self.settle(agent)
        self.assertEqual([self.text_of(m) for m in self.answers(agent)], ['reply #1'])
        self.assertEqual(self.requests, [], 'сценарий наружу не ходит: актов генерации нет')
        text, code = SEEN[0]
        self.assertIn('hello there', text)
        self.assertTrue(text.startswith('system:'), text[:92])
        self.assertIn('\nuser:\n', text)
        self.assertTrue(code.startswith(self.SCRIPT_TEXT))
        self.assertTrue(code.rstrip().endswith('agent(value)'), 'точка входа агента — вызов agent(value)')

    async def test_each_turn_asks_the_script_again(self):
        agent = self.agent()
        self.add(agent, 'one')
        await self.settle(agent)
        self.add(agent, 'two')
        await self.settle(agent, answers=2)
        self.assertEqual([self.text_of(m) for m in self.answers(agent)], ['reply #1', 'reply #2'])
        self.assertIn('assistant:\nreply #1', SEEN[1][0], 'прошлая реплика агента — в тексте запроса')

    async def test_a_missing_script_is_a_marker_and_a_warning(self):
        os.remove(self.script)
        agent = self.agent()
        self.add(agent, 'hello')
        await self.settle(agent)
        [answer] = self.answers(agent)
        self.assertTrue(self.text_of(answer).startswith('SCENARIO_ERROR: '), self.text_of(answer))
        self.assertTrue(self.notifications(self.kernel, code=FAILED))


class NoTyphonTest(ScenarioCase):
    REGISTER = False

    async def test_no_effector_is_a_marker_and_a_warning(self):
        agent = self.agent()
        self.add(agent, 'hello')
        await self.settle(agent)
        [answer] = self.answers(agent)
        self.assertIn('SCENARIO_ERROR: ', self.text_of(answer))
        self.assertIn(EFFECTOR, self.text_of(answer))
