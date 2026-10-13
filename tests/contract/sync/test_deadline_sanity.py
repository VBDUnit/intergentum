# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 4.2 (X-03, WP-07, BL-02; арх 006 §2): одна фабрика предиката «не позже момента» в слое —
`deadline_sanity(seconds, clock)`, и ожидание задачи с дедлайном `TaskHandle.result_within_async`. Часы — у
вызывающего: здесь поддельные, время идёт только тогда, когда тест его двигает."""
import asyncio

from sync.base import deadline_sanity
from sync.errors import WaitExhaustedError
from sync.tasks import spawn_task
from tests.contract.sync._support import QUANTUM, SyncAsyncContractCase, SyncContractCase


class _Clock:
    def __init__(self, now=1992.0905):
        self.now = now
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.now


class DeadlineSanityTest(SyncContractCase):
    def test_true_until_the_moment_then_false_for_good(self):
        clock = _Clock()
        sanity = deadline_sanity(9.05, clock)
        self.assertTrue(sanity())
        clock.now += 9.0
        self.assertTrue(sanity())
        clock.now += 0.05
        self.assertFalse(sanity(), 'момент наступил — ждать больше нечего')
        clock.now -= 5
        self.assertTrue(sanity(), 'предикат — только сравнение с часами вызывающего, своей памяти «истекло» нет')

    def test_moment_is_taken_once_at_creation(self):
        clock = _Clock()
        sanity = deadline_sanity(5, clock)
        clock.now += 4
        self.assertTrue(sanity())
        clock.now += 1
        self.assertFalse(sanity(), 'дедлайн отсчитан от создания, не от первого вопроса')

    def test_non_positive_seconds_mean_already_expired(self):
        clock = _Clock()
        self.assertFalse(deadline_sanity(0, clock)())
        self.assertFalse(deadline_sanity(-1, clock)())

    def test_alive_is_checked_together(self):
        clock = _Clock()
        state = {'alive': True}
        sanity = deadline_sanity(10, clock, alive=lambda: state['alive'])
        self.assertTrue(sanity())
        state['alive'] = False
        self.assertFalse(sanity(), 'система остановлена — ждать нечего и до дедлайна')

    def test_arguments_are_checked(self):
        clock = _Clock()
        for seconds in (None, '5', True):
            with self.assertRaises(TypeError):
                deadline_sanity(seconds, clock)
        with self.assertRaises(TypeError):
            deadline_sanity(5, 1992)
        with self.assertRaises(TypeError):
            deadline_sanity(5, clock, alive=True)


class ResultWithinTest(SyncAsyncContractCase):
    async def test_result_within_the_deadline(self):
        async def body():
            return 905

        handle = spawn_task(body, name='within-ok')
        self.assertEqual(await handle.result_within_async(5, asyncio.get_running_loop().time, QUANTUM), 905)

    async def test_deadline_exhausts_the_wait_but_does_not_cancel_the_task(self):
        clock = _Clock()
        release = asyncio.Event()

        async def body():
            await release.wait()
            return 'поздно'

        handle = spawn_task(body, name='within-late')
        waiting = asyncio.ensure_future(handle.result_within_async(1, clock, QUANTUM))
        await asyncio.sleep(QUANTUM * 2)
        self.assertFalse(waiting.done(), 'часы стоят — дедлайн не наступил')
        clock.now += 1
        with self.assertRaises(WaitExhaustedError):
            await asyncio.wait_for(waiting, 5)
        self.assertFalse(handle.is_done(), 'решение об отмене — у вызывающего')
        release.set()
        self.assertEqual(await handle.result_within_async(5, asyncio.get_running_loop().time, QUANTUM), 'поздно')

    async def test_alive_false_exhausts_the_wait(self):
        async def body():
            await asyncio.sleep(60)

        handle = spawn_task(body, name='within-dead')
        self.addAsyncCleanup(_cancel, handle)
        with self.assertRaises(WaitExhaustedError):
            await asyncio.wait_for(handle.result_within_async(60, _Clock(), QUANTUM, alive=lambda: False), 5)


async def _cancel(handle):
    handle.cancel()
