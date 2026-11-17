# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Остановка генерации в любой фазе (письмо сессии GUI 12.11, решение владельца: кнопка «Стоп» окна зовёт
`inference_abort_generation`). Раньше остановка срабатывала только при открытом потоке; генерация же идёт и раньше —
в очереди к провайдеру (`queued`), в паузе перед повтором (`waiting_retry`), при подключении (`sending`).

После остановки: фазы нет, следа провала (`inference.generation_failed`) нет — это воля человека, не сбой; повтора
нет; новое сообщение ленты — новая генерация. При подключении задача не отменяется посреди акта открытия потока
(открытый поток потерялся бы): остановка ждёт, пока поток откроется, и закрывает его."""
import importlib

from kernel.action_context import identity_of
from tests.stand.inference._support import MODULE, TESTER, as_module
from tests.stand.inference.test_gui_stand import RU
from tests.stand.inference.test_provider_stand import FAST_RETRY
from tests.stand.inference.test_resilience_stand import FAILURE, PHASE, LmStudioCase

#: Пауза перед повтором — заведомо дольше теста: остановка обязана прийти в неё.
SLOW_RETRY = {('generation', 'retry_backoff_sec'): 30.0}


class StopCase(LmStudioCase):
    async def abort(self, agent):
        with as_module(TESTER):
            return await self.kernel.modules.kernel_call_module_function_async(MODULE, 'inference_abort_generation',
                                                                               agent)

    async def menu_visible(self, agent):
        with as_module('gui'):
            answer = await self.kernel.modules.kernel_call_module_function_async(
                MODULE, 'gui_activity_menu_state', agent, ['stop'], RU)
        return answer['items']['stop']['visible']

    async def wait_phase(self, agent, value):
        ok = await self.wait_for(lambda: self.semilocal(agent, PHASE) == value, 5.0)
        self.assertTrue(ok, f'генерация дошла до фазы {value}')

    def assert_stopped(self, agent):
        self.assertIsNone(self.semilocal(agent, PHASE), 'фазы нет — генерации нет')
        self.assertIsNone(self.failure(agent), 'остановка — воля человека, не провал')

    async def assert_alive_after(self, agent, requests):
        await self.quiet()
        self.assertEqual(len(self.requests), requests, 'после остановки генерация сама не возобновляется')
        self.add(agent, 'go on')
        ok = await self.wait_for(lambda: len(self.requests) > requests, 5.0)
        self.assertTrue(ok, 'новое сообщение — новая генерация (замок отпущен)')
        await self.abort(agent)                          # в какой бы фазе она ни была — до выгрузки модуля
        self.assertIsNone(self.semilocal(agent, PHASE))


class StopInQueueTest(StopCase):
    SCRIPT = ([{'stall': 0.6}, {'content': 'ok'}],)

    async def test_a_queued_generation_stops(self):
        first, second = self.agent(), self.agent()
        self.add(first, 'hi')
        await self.wait_for(lambda: len(self.requests) == 1, 5.0)
        self.add(second, 'hi')
        await self.wait_phase(second, 'queued')
        self.assertIs(await self.abort(second), True)
        self.assert_stopped(second)
        await self.settle(first)
        await self.assert_alive_after(second, 1)


class StopInRetryPauseTest(StopCase):
    SCRIPT = ([{'fail': 'reset', 'attempts': 1}, {'content': 'ok'}],)
    OVERRIDES = SLOW_RETRY

    async def test_a_generation_waiting_for_a_retry_stops(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_phase(agent, 'waiting_retry')
        self.assertTrue(await self.menu_visible(agent), 'пункт меню «Остановить генерацию» виден и в паузе повтора')
        self.assertIs(await self.abort(agent), True)
        self.assertFalse(await self.menu_visible(agent), 'остановлен — пункта нет')
        self.assert_stopped(agent)
        self.assertFalse(self.notifications(self.kernel, 'inference.retry_exhausted'), 'повторы не «исчерпаны»')
        await self.assert_alive_after(agent, 1)


class StopWhileConnectingTest(StopCase):
    SCRIPT = ([{'connect_stall': 0.6}, {'content': 'one two three'}],)
    OVERRIDES = FAST_RETRY

    async def test_a_connecting_generation_stops_and_the_stream_is_closed(self):
        agent = self.agent()
        self.add(agent, 'hi')
        await self.wait_phase(agent, 'sending')
        self.assertIs(await self.abort(agent), True)
        self.assert_stopped(agent)
        self.assertEqual(len(self.finishes), 1, 'открывшийся поток закрыт')
        self.assertEqual(self.finishes[0][1], 'abort')
        store = self.kernel.acts._quarantine_for(identity_of(MODULE))
        self.assertEqual(store.talon_count(), 0, 'потока без хозяина не осталось')
        self.assertEqual(self.answers(agent), [], 'ответа нет: остановили до первой порции')
        await self.assert_alive_after(agent, 1)


class StopAndWatchdogTest(StopCase):
    """Причины отмены накладываются до доставки CancelledError — без зависимости от таймингов ОС."""

    SCRIPT = ([{'content': 'first'}, {'stall': 0.6}, {'content': 'last'}],)
    OVERRIDES = {**FAST_RETRY, ('generation', 'chunk_tokens'): 1}

    async def race(self, stop_first):
        agent = self.agent()
        self.add(agent, 'hi')
        self.assertTrue(await self.wait_for(lambda: self.answers(agent) and self.answers(agent)[0].chunks, 5.0))
        state = importlib.import_module('modules.inference.state')
        watchdog = importlib.import_module('modules.inference.pipeline.watchdog')
        found, record = state.STREAMS.try_get(agent)
        self.assertTrue(found)
        control, handle = state.TASKS.try_get(agent)[1]
        if stop_first:
            control.request_stop(handle)
        with as_module(MODULE):
            watchdog._cut(state.CTX, agent, record)
        self.assertTrue(await self.abort(agent))
        self.assertEqual(len(self.requests), 1, 'стоп сильнее таймаута при любом порядке запросов')
        self.assertEqual([mode for _talon, mode in self.finishes], ['abort'])
        self.assert_stopped(agent)
        answer = self.meta_of(self.answers(agent)[0])
        self.assertTrue(answer['inference.interrupted'])
        self.assertEqual(answer['inference.usage']['interrupted_by'], 'cancelled')
        await self.assert_alive_after(agent, 1)

    async def test_watchdog_then_stop_does_not_retry(self):
        await self.race(False)

    async def test_stop_then_watchdog_does_not_retry(self):
        await self.race(True)

    async def test_a_previous_stream_cannot_cancel_a_new_generation(self):
        agent = self.agent()
        self.add(agent, 'hi')
        self.assertTrue(await self.wait_for(lambda: self.answers(agent) and self.answers(agent)[0].chunks, 5.0))
        state = importlib.import_module('modules.inference.state')
        watchdog = importlib.import_module('modules.inference.pipeline.watchdog')
        old = state.STREAMS.try_get(agent)[1]
        await self.abort(agent)
        self.add(agent, 'continue')
        self.assertTrue(await self.wait_for(lambda: state.STREAMS.contains(agent), 5.0))
        with as_module(MODULE):
            watchdog._cut(state.CTX, agent, old)
        await self.settle(agent, 2)
        self.assertEqual(len(self.requests), 2)
        self.assertFalse(self.notifications(self.kernel, 'inference.watchdog_interrupted'))
        self.assertFalse(self.meta_of(self.answers(agent)[-1]).get('inference.interrupted'))
