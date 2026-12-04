# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Продолжение полуответа по запросу (`inference_continue_generation`; ТЗ `TZ_loop_guard_12_11` §10, решение
владельца 12.11 №3: закрытие размышлений — там, где провайдер умеет продолжение). Тот же путь, что у политики ретрая
`continuation` (арх §17а): следующая генерация доделывает названный ответ агента в то же сообщение способом карточки
модели; оборван он был по просьбе или нет — неважно, просьба явная. Способа у модели нет — `False`, ничего не
ставится. Умеет ли модель продолжать — поле `continuation` у `inference_get_provider_for`."""
from tests.stand.inference._support import InferenceStandCase, MODULE, TESTER, as_module

#: Первый ход висит, пока его не оборвут; второй — продолжение.
HALF = ([{'content': 'one two '}, {'stall': 5}], [{'content': 'three'}])


def model_card(style, model='dummy-model'):
    return f'\n[models.{model}]\ncontinuation_style = "{style}"\n'


class ContinueCase(InferenceStandCase):
    SCRIPT = HALF

    def call(self, name, *args):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, name, *args)

    async def abort(self, agent):
        with as_module(TESTER):
            return await self.kernel.modules.kernel_call_module_function_async(MODULE, 'inference_abort_generation',
                                                                               agent)

    async def half(self, agent):
        """Первый ход дописал «one two » и висит — оборвать его."""
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.answers(agent) and self.text_of(self.answers(agent)[0]) == 'one two ',
                                 5.0)
        self.assertTrue(ok, self.dump(agent))
        self.assertIs(await self.abort(agent), True)
        return self.answers(agent)[0]


class ContinueTest(ContinueCase):
    SETTINGS_TAIL = model_card('autoprefill')

    async def test_an_aborted_answer_is_finished_on_request(self):
        agent = self.agent()
        half = await self.half(agent)
        self.assertEqual(self.call('inference_get_provider_for', agent)['continuation'], 'autoprefill')
        self.assertIs(self.call('inference_continue_generation', agent, half.id), True)
        ok = await self.wait_for(lambda: [self.text_of(m) for m in self.answers(agent)] == ['one two three']
                                 and self.meta_of(self.answers(agent)[0]).get('inference.token_receiving') is False,
                                 5.0)
        self.assertTrue(ok, self.dump(agent))
        self.assertEqual(self.request()['continuation'], 'autoprefill')
        tail = self.request()['messages'][-1]
        self.assertEqual((tail['role'], tail['content']), ('assistant', 'one two '))
        self.assertNotIn('inference.interrupted', self.meta_of(self.answers(agent)[0]), 'доделан — не оборван')

    async def test_a_prefix_starts_the_continuation_in_the_answer_field(self):
        """Перехватчик зацикливаний закрывает размышление мостиком: продолжение начинается с данного текста в поле ответа
        (чанк кладёт инференс — поле ответа его метка), модель доделывает уже после него."""
        agent = self.agent()
        half = await self.half(agent)
        self.assertIs(self.call('inference_continue_generation', agent, half.id, 'Answer: '), True)
        ok = await self.wait_for(lambda: self.text_of(self.answers(agent)[0]) == 'one two Answer: three'
                                 and self.meta_of(self.answers(agent)[0]).get('inference.token_receiving') is False,
                                 5.0)
        self.assertTrue(ok, self.dump(agent))
        bridge = [chunk for chunk in self.answers(agent)[0].chunks if chunk.text.startswith('Answer: ')]
        self.assertEqual([self.field_of(chunk) for chunk in bridge], ['content'])
        tail = self.request()['messages'][-1]
        self.assertTrue(tail['content'].endswith('Answer: '), tail)

    async def test_only_the_last_own_answer_can_be_continued(self):
        agent = self.agent()
        half = await self.half(agent)
        self.add(agent, 'next question')
        await self.wait_for(lambda: len(self.requests) == 2, 5.0)
        with self.assertRaises(ValueError):
            self.call('inference_continue_generation', agent, half.id)
        with self.assertRaises(ValueError):
            self.call('inference_continue_generation', self.room_id, half.id)


class NoStyleTest(ContinueCase):
    """Карточка модели способа не знает (умолчание `none`): продолжать нечем — `False`, генерации нет."""

    async def test_no_way_to_continue_is_false(self):
        agent = self.agent()
        half = await self.half(agent)
        self.assertIsNone(self.call('inference_get_provider_for', agent)['continuation'])
        self.assertIs(self.call('inference_continue_generation', agent, half.id), False)
        await self.quiet()
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.text_of(self.answers(agent)[0]), 'one two ')
