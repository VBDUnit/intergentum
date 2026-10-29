# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фаза генерации в мете агента (ТЗ 2.2д §6; решение владельца 29.10): `inference.phase` — `preparing` → `sending` →
`prefill` → `receiving`, между попытками — `waiting_retry`; генерации нет — ключа нет. Интерфейс видит весь путь
запроса единообразно для всех провайдеров."""
from tests.stand.inference._support import InferenceStandCase

PHASE = 'inference.phase'


class PhaseCase(InferenceStandCase):
    def phase(self, agent):
        activity = self.kernel.activities.kernel_find_activity_atomic(agent)
        found, value = activity.meta.find_visible(PHASE)
        return value if found else None

    async def seen(self, agent, phase, seconds=5.0):
        return await self.wait_for(lambda: self.phase(agent) == phase, seconds)


class PrefillTest(PhaseCase):
    """Поток открыт, первая порция молчит — модель читает контекст."""
    SCRIPT = ([{'stall': 0.6}, {'content': 'one two three'}],)

    async def test_prefill_then_no_phase(self):
        agent = self.agent()
        self.add(agent, 'hi')
        self.assertTrue(await self.seen(agent, 'prefill'), 'запрос принят, токенов ещё нет')
        await self.settle(agent)
        await self.quiet()
        self.assertIsNone(self.phase(agent), 'генерация кончилась — ключа нет')


class ReceivingTest(PhaseCase):
    OVERRIDES = {('generation', 'chunk_tokens'): 1}
    EXTRA = {'portion_delay_sec': 0.2}
    SCRIPT = ([{'content': 'one two three four five six'}],)

    async def test_receiving_while_tokens_flow(self):
        agent = self.agent()
        self.add(agent, 'hi')
        self.assertTrue(await self.seen(agent, 'receiving'), 'токены идут')
        await self.settle(agent)
        await self.quiet()
        self.assertIsNone(self.phase(agent))


class RetryTest(PhaseCase):
    OVERRIDES = {('generation', 'retry_backoff_sec'): 0.6}
    SCRIPT = ([{'fail': 'reset', 'attempts': 1}, {'content': 'ok'}],)

    async def test_waiting_retry_between_attempts(self):
        agent = self.agent()
        self.add(agent, 'hi')
        self.assertTrue(await self.seen(agent, 'waiting_retry'), 'сбой — ждём повтора')
        await self.settle(agent)
        await self.quiet()
        self.assertIsNone(self.phase(agent))
