# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Живучесть генерации (письмо сессии модулей 10.11, трасса `stable`; решения владельца 10.11).

1. Ошибка в теле потока — по умолчанию сбой движка (`terminated`, `fetch failed`, выгрузка модели), повторяется как
   обрыв сети; окончательна — только по признакам плохого запроса из диалекта (`body_error_final_signs`).
2. Окончательный отказ и исчерпанные повторы не немые: ERROR с id агента и мета агента `inference.generation_failed`
   (что не удалось и почему) — окно её показывает; удачная генерация её снимает.
3. Предел одновременных генераций к провайдеру (`max_parallel`; у локального по умолчанию 1): остальные ждут в фазе
   `queued`, потом идут сами."""
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.notifications import SEVERITY_ERROR
from tests.stand.inference._support import MODULE, as_module
from tests.stand.inference.test_provider_stand import FAST_RETRY, ProviderStandCase

FAILURE = 'inference.generation_failed'
PHASE = 'inference.phase'
#: Тело ошибки движка, не говорящее о плохом запросе (так LM Studio оборвал поток в трассе `stable`).
ENGINE_DOWN = '{"message":"terminated"}'
#: Тело ошибки о плохом запросе: контекст длиннее окна (признак из диалекта `lmstudio`).
CONTEXT_TOO_LONG = '{"error":"Trying to keep the first 9050 tokens when context the overflows. However, the model is ' \
                   'loaded with context length of only 4096 tokens, which is not enough."}'


class LmStudioCase(ProviderStandCase):
    OVERRIDES = FAST_RETRY

    def write_settings(self, script=(), **kwargs):
        kwargs['dialect'] = 'lmstudio'
        super().write_settings(script, **kwargs)

    def failure(self, agent):
        return self.semilocal(agent, FAILURE)

    def semilocal(self, agent, key):
        activity = self.acts.kernel_find_activity_atomic(agent)
        found, value = activity.meta.find_visible(key)
        return value if found else None


class EngineFailureInBodyIsRetriedTest(LmStudioCase):
    SCRIPT = ([{'fail': 'stream_error', 'body': ENGINE_DOWN, 'attempts': 1}, {'content': 'ok'}],)

    async def test_an_engine_failure_in_the_body_is_retried_like_a_network_failure(self):
        agent = self.agent()
        await self.generate(agent)
        self.assertEqual(len(self.requests), 2, 'обрыв движка — повтор')
        self.assertEqual([self.text_of(m) for m in self.answers(agent)], ['ok'])
        self.assertIsNone(self.failure(agent), 'удалось — следа провала нет')


class BadRequestInBodyIsFinalTest(LmStudioCase):
    SCRIPT = ([{'fail': 'stream_error', 'body': CONTEXT_TOO_LONG}],)

    async def test_a_bad_request_in_the_body_is_final_and_loud(self):
        agent = self.agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.notifications(self.kernel, 'inference.stream_body_error'), 5.0)
        self.assertTrue(ok)
        await self.quiet()
        self.assertEqual(len(self.requests), 1, 'плохой запрос не повторяется')
        note = self.notifications(self.kernel, 'inference.stream_body_error')[0]
        self.assertEqual(note.severity, SEVERITY_ERROR)
        self.assertIn(agent.value, str(note.payload), 'оповещение называет агента')
        failure = self.failure(agent)
        self.assertIsInstance(failure, dict, 'след провала — в мете агента')
        self.assertEqual(failure['kind'], 'body')
        self.assertIn('context', failure['detail'])


class ExhaustedIsVisibleTest(LmStudioCase):
    SCRIPT = ([{'fail': 'stream_error', 'body': ENGINE_DOWN}],)
    OVERRIDES = {**FAST_RETRY, ('generation', 'retry_max'): 2}

    async def test_exhausted_retries_leave_a_trace_on_the_agent(self):
        agent = self.agent()
        self.add(agent, 'hi')
        ok = await self.wait_for(lambda: self.notifications(self.kernel, 'inference.retry_exhausted'), 5.0)
        self.assertTrue(ok)
        self.assertEqual(len(self.requests), 3)
        failure = await self.wait_value(lambda: self.failure(agent))
        self.assertEqual(failure['kind'], 'network')
        self.assertEqual(failure['attempts'], 3)

    async def wait_value(self, read):
        await self.wait_for(lambda: read() is not None, 5.0)
        return read()


class FailureClearsOnSuccessTest(LmStudioCase):
    async def test_the_next_successful_generation_removes_the_trace(self):
        agent = self.agent()
        with as_module(MODULE):
            self.acts.kernel_find_activity_atomic(agent).meta.set(
                AREA_SEMILOCAL, FAILURE, {'kind': 'body', 'provider': 'dummy', 'model': 'm', 'attempts': 1,
                                          'detail': 'прошлый провал'})
        self.assertIsNotNone(self.failure(agent))
        await self.generate(agent)
        self.assertIsNone(self.failure(agent))


class ParallelLimitTest(LmStudioCase):
    """Локальный провайдер по умолчанию — одна генерация разом: вторая ждёт в `queued`, потом идёт сама."""
    SCRIPT = ([{'stall': 0.6}, {'content': 'ok'}],)

    async def test_a_second_generation_waits_for_the_first(self):
        first, second = self.agent(), self.agent()
        self.add(first, 'hi')
        await self.wait_for(lambda: len(self.requests) == 1, 5.0)
        self.add(second, 'hi')
        ok = await self.wait_for(lambda: self.semilocal(second, PHASE) == 'queued', 5.0)
        self.assertTrue(ok, 'вторая генерация ждёт своей очереди')
        self.assertEqual(len(self.requests), 1, 'к провайдеру — одна генерация разом')
        await self.settle(first)
        await self.settle(second)
        self.assertEqual(len(self.requests), 2)


class ParallelUnlimitedTest(LmStudioCase):
    SCRIPT = ([{'stall': 0.6}, {'content': 'ok'}],)
    PROVIDER = 'max_parallel = 0'

    async def test_zero_means_no_limit(self):
        first, second = self.agent(), self.agent()
        self.add(first, 'hi')
        self.add(second, 'hi')
        ok = await self.wait_for(lambda: len(self.requests) == 2, 5.0)
        self.assertTrue(ok, 'без предела — обе разом')
        await self.settle(first)
        await self.settle(second)
