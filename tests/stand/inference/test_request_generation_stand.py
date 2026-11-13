# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Запустить генерацию» (`inference_request_generation`; ТЗ `TZ_loop_guard_12_11` §10, решение владельца 12.11:
остановить есть — запустить открыть публичной функцией). Тот же путь, что у нового сообщения ленты: гейт, замок,
задача. Нужна стражу зацикливаний для перезапуска шага без пломбы (регулировка агента генерацию не будит)."""
from kernel.entities.meta import AREA_GLOBAL
from tests.stand.inference._support import InferenceStandCase, MODULE, TESTER, as_module


class RequestGenerationTest(InferenceStandCase):
    SCRIPT = ([{'stall': 0.4}, {'content': 'ok'}],)

    def request_generation(self, agent):
        with as_module(TESTER):
            return self.kernel.modules.kernel_call_module_function_non_atomic(MODULE, 'inference_request_generation',
                                                                              agent)

    async def test_a_quiet_feed_gets_a_generation_on_request(self):
        agent = self.agent()
        await self.quiet()                               # задача рождения агента отработала: генерировать было нечего
        activity = self.acts.kernel_find_activity_atomic(agent)
        with as_module('roles'):
            with activity.meta.scope(AREA_GLOBAL, 'inference.disable'):
                self.add(agent, 'hi')                    # реплика легла, генерацию не позвала
        await self.quiet()
        self.assertEqual(self.requests, [], 'вставка под скоупом не будит')
        self.assertIs(self.request_generation(agent), True)
        ok = await self.wait_for(lambda: len(self.requests) == 1, 5.0)
        self.assertTrue(ok, 'генерация пошла по запросу')
        self.assertIs(self.request_generation(agent), False, 'уже идёт — второй не ставится')
        await self.settle(agent)
        await self.quiet()
        self.assertEqual(len(self.requests), 1, 'запрос во время генерации не взводит повтор')

    async def test_not_an_agent_is_an_error(self):
        with self.assertRaises(ValueError):
            self.request_generation(self.room_id)
