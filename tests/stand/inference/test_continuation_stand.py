# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ветка `continuation` политики ретрая (арх инференса §17а; вердикты 10 к отчёту 2.2 и 20.10, вопрос 7 (а); шаг 1 —
оборванный текст без вызовов): полуответ остаётся в ленте целиком и доделывается НОВЫМ запросом в то же сообщение;
способ — `continuation_style` слитой карточки модели. Доделать нельзя (способа нет) — по настройке
`[generation].continuation_fallback`: `error` (умолчание — полуответ цел, ошибка) либо `restart` (полуответ прочь,
повтор с нуля). Ни одной порции не пришло — продолжать нечего, обычный повтор. Обрыв по просьбе (`abort`) не
доделывается. Поток прошлой жизни, влитый из снимка и закрытый сторожем, доделывается так же."""
from kernel.notifications import SEVERITY_ERROR
from tests.stand.inference._support import InferenceStandCase, MODULE, TESTER, as_module

POLICY = {('generation', 'retry_backoff_sec'): 0.01, ('generation', 'retry_policy'): 'continuation'}
HALF_THEN_REST = ([{'content': 'one two '}, {'fail': 'reset', 'attempts': 1}], [{'content': 'three'}])


def model_card(style, model='dummy-model'):
    return f'\n[models.{model}]\ncontinuation_style = "{style}"\n'


class ContinuationStandCase(InferenceStandCase):
    SCRIPT = HALF_THEN_REST
    OVERRIDES = POLICY

    def errors(self):
        return [n for n in self.notifications(self.kernel) if n.severity == SEVERITY_ERROR]

    def texts(self, agent):
        return [self.text_of(m) for m in self.answers(agent)]

    async def finished(self, agent, text):
        """Ждать доделанный ответ: полуответ тоже «не принимает» (М-5), `settle` на нём уже бы вернулся."""
        def done():
            mine = self.answers(agent)
            return [self.text_of(m) for m in mine] == [text] and all(
                self.meta_of(m).get('inference.token_receiving') is False
                and 'inference.interrupted' not in self.meta_of(m) for m in mine)
        ok = await self.wait_for(done, 5.0)
        self.assertTrue(ok, self.dump(agent))


class AutoprefillTest(ContinuationStandCase):
    SETTINGS_TAIL = model_card('autoprefill')

    async def test_the_half_answer_is_finished_in_the_same_message(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.finished(agent, 'one two three')
        meta = self.meta_of(self.answers(agent)[0])
        self.assertIs(meta.get('inference.token_receiving'), False)
        self.assertNotIn('inference.interrupted', meta, 'доделанный ответ — не оборванный')
        self.assertEqual(len(self.requests), 2)
        tail = self.request()['messages'][-1]
        self.assertEqual((tail['role'], tail['content']), ('assistant', 'one two '), 'полуответ — префиксом ассистента')
        self.assertEqual(self.request()['continuation'], 'autoprefill')
        self.assertEqual(self.errors(), [])


class UserInstructionTest(ContinuationStandCase):
    SETTINGS_TAIL = model_card('user_instruction')

    async def test_the_half_answer_goes_inside_a_user_instruction(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.finished(agent, 'one two three')
        messages = self.request()['messages']
        self.assertEqual(messages[-1]['role'], 'user', 'последней — реплика пользователя (prefill отвергается)')
        self.assertIn('one two ', messages[-1]['content'])
        self.assertNotIn('assistant', [m['role'] for m in messages[1:]], 'полуответ ассистентом не дублируется')


class NoStyleErrorTest(ContinuationStandCase):
    """Способа у модели нет (`none` — умолчание карточки): полуответ цел, ошибка, повтора нет."""

    async def test_the_half_answer_stays_and_an_error_is_raised(self):
        agent = self.agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.notifications(self.kernel, 'inference.continuation_unavailable'), 5.0)
        self.assertTrue(ok, self.dump(agent))
        await self.quiet()
        self.assertEqual(len(self.requests), 1, 'с нуля не повторяли')
        self.assertEqual(self.texts(agent), ['one two '])
        self.assertIs(self.meta_of(self.answers(agent)[0]).get('inference.interrupted'), True)
        self.assertEqual([n.severity for n in self.notifications(self.kernel, 'inference.continuation_unavailable')],
                         [SEVERITY_ERROR])


class NoStyleRestartTest(ContinuationStandCase):
    OVERRIDES = {**POLICY, ('generation', 'continuation_fallback'): 'restart'}
    SCRIPT = ([{'content': 'one two '}, {'fail': 'reset', 'attempts': 1}, {'content': 'three'}],)

    async def test_restart_drops_the_half_and_answers_anew(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.finished(agent, 'one two three')
        await self.quiet()
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.request()['messages'][-1]['role'], 'user', 'повтор с нуля — без полуответа')
        self.assertEqual(self.notifications(self.kernel, 'inference.continuation_unavailable'), ())


class BeforeFirstPortionTest(ContinuationStandCase):
    SCRIPT = ([{'fail': 'reset', 'attempts': 1}, {'content': 'ok'}],)

    async def test_nothing_to_continue_is_a_plain_retry(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.settle(agent)
        self.assertEqual(self.texts(agent), ['ok'])
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.errors(), [])


class AbortIsNotContinuedTest(ContinuationStandCase):
    SETTINGS_TAIL = model_card('autoprefill')
    SCRIPT = ([{'content': 'one two '}, {'stall': 5}], [{'content': 'three'}])
    OVERRIDES = {**POLICY, ('generation', 'chunk_tokens'): 1}

    async def test_an_aborted_answer_stays_as_is(self):
        agent = self.agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.answers(agent) and self.answers(agent)[0].chunks, 5.0)
        self.assertTrue(ok)
        with as_module(TESTER):
            done = await self.kernel.modules.kernel_call_module_function_async(MODULE, 'inference_abort_generation',
                                                                              agent)
        self.assertIs(done, True)
        await self.quiet(0.5)
        self.assertEqual(len(self.requests), 1, 'прерванное по просьбе не доделывается')
        self.assertIs(self.meta_of(self.answers(agent)[0]).get('inference.interrupted'), True)


class SnapshotOrphanTest(ContinuationStandCase):
    """Приоритетный случай канона: поток прошлой жизни, влитый из снимка, сторож закрывает — и он доделывается."""
    SETTINGS_TAIL = model_card('autoprefill')
    SCRIPT = ([{'content': 'one two '}, {'stall': 5}], [{'content': 'three'}])
    OVERRIDES = {**POLICY, ('generation', 'watchdog_timeout_sec'): 0.3, ('generation', 'watchdog_period_sec'): 0.1}

    async def test_a_loaded_orphan_is_continued(self):
        agent = self.agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.answers(agent) and self.answers(agent)[0].chunks, 5.0)
        self.assertTrue(ok)
        frame = self.snapshot_i(self.kernel)
        await self.load_world(self.kernel, frame)
        ok = await self.wait_for(lambda: self.texts(agent) == ['one two three']
                                 and self.meta_of(self.answers(agent)[0]).get('inference.token_receiving') is False,
                                 5.0)
        self.assertTrue(ok, self.dump(agent))
        self.assertEqual(self.request()['messages'][-1]['content'], 'one two ')


class FirstPortionEventTest(ContinuationStandCase):
    """Вердикт 20.10, вопрос 7 (б): у продолжения своё «пришла первая порция» — время до первого токена нового запроса."""
    SETTINGS_TAIL = model_card('autoprefill')

    async def test_each_request_reports_its_first_portion(self):
        seen = []
        with as_module(TESTER):
            self.kernel.modules.kernel_call_module_function_atomic(
                MODULE, 'subscribe_before_receive_event_sync', seen.append)
        agent = self.agent()
        self.add(agent, 'hi')
        await self.finished(agent, 'one two three')
        self.assertEqual(len(seen), 2, 'первая порция — у каждого запроса, и у продолжения')
        self.assertEqual(seen[0]['message_id'], seen[1]['message_id'], 'сообщение ответа одно')
