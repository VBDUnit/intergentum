# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты `AsyncPeriodicTimer` (арх 006 §3; вердикт архитектора 1.6: периодический фон — примитивом слоя).

Контракт: обратный вызов зовётся по истечении периода (`woken=False`) и досрочно по `poke()` (`woken=True`);
вызовы не накладываются; `stop()` завершает задачу; исключение обратного вызова отдаётся `on_error`, таймер
живёт дальше; `sanity` = «нет» останавливает таймер сам; ожидание квантовано (квант меньше периода).
"""
import asyncio

from sync.async_floor import AsyncAutoResetEvent, AsyncManualResetEvent
from sync.threads import spawn_thread
from sync.timers import AsyncPeriodicTimer
from tests.contract.sync._support import QUANTUM, SyncAsyncContractCase, deadline_sanity

#: Период таймера в тестах: 40 мс — восемь квантов по 5 мс, чтобы досрочная побудка была заметно раньше периода.
PERIOD = 0.04
#: Долгий период — на порядок больше дедлайна ожидания в тесте: без побудки он не истечёт никогда за тест.
LONG_PERIOD = 60.0


class _Recorder:
    def __init__(self, gate=None):
        self.calls = []
        self.fired = AsyncManualResetEvent(name='fired')
        self.gate = gate
        self.active = 0
        self.max_active = 0

    async def __call__(self, woken):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            self.calls.append(woken)
            self.fired.set()
            if self.gate is not None:
                await self.gate.wait(deadline_sanity(), QUANTUM)
        finally:
            self.active -= 1


class TimerContractTest(SyncAsyncContractCase):
    async def test_period_elapses_without_poke(self):
        """Без побудки обратный вызов приходит по истечении периода с `woken=False`."""
        recorder = _Recorder()
        timer = AsyncPeriodicTimer(PERIOD, recorder, name='t', sanity=deadline_sanity(), quantum=QUANTUM)
        timer.start(asyncio.get_running_loop())
        await recorder.fired.wait(deadline_sanity(), QUANTUM)
        self.assertEqual(recorder.calls[0], False)
        timer.stop()
        await self._stopped(timer)

    async def test_poke_wakes_early_with_woken_true(self):
        """`poke()` будит раньше периода: обратный вызов получает `woken=True`; побудка из чужого потока — тоже."""
        recorder = _Recorder()
        timer = AsyncPeriodicTimer(LONG_PERIOD, recorder, name='t', sanity=deadline_sanity(), quantum=QUANTUM)
        timer.start(asyncio.get_running_loop())
        timer.poke()
        await recorder.fired.wait(deadline_sanity(), QUANTUM)
        self.assertEqual(recorder.calls, [True])
        recorder.fired.clear()
        thread = spawn_thread(timer.poke, sanity=deadline_sanity(), name='poker')
        await recorder.fired.wait(deadline_sanity(), QUANTUM)
        await thread.result_async(deadline_sanity(), QUANTUM)
        self.assertEqual(recorder.calls, [True, True])
        timer.stop()
        await self._stopped(timer)

    async def test_poke_before_start_fires_first_callback_immediately(self):
        recorder = _Recorder()
        timer = AsyncPeriodicTimer(LONG_PERIOD, recorder, name='t', sanity=deadline_sanity(), quantum=QUANTUM)
        timer.poke()
        timer.start(asyncio.get_running_loop())
        await recorder.fired.wait(deadline_sanity(), QUANTUM)
        self.assertEqual(recorder.calls, [True])
        timer.stop()
        await self._stopped(timer)

    async def test_callbacks_never_overlap(self):
        """Пока обратный вызов не завершился, следующий не начинается — даже под шквалом побудок."""
        gate = AsyncManualResetEvent(name='gate')
        recorder = _Recorder(gate)
        timer = AsyncPeriodicTimer(PERIOD, recorder, name='t', sanity=deadline_sanity(), quantum=QUANTUM)
        timer.start(asyncio.get_running_loop())
        await recorder.fired.wait(deadline_sanity(), QUANTUM)
        for _ in range(5):
            timer.poke()
            await asyncio.sleep(0)
        self.assertEqual(recorder.max_active, 1)
        self.assertEqual(len(recorder.calls), 1)
        gate.set()
        timer.stop()
        await self._stopped(timer)
        self.assertEqual(recorder.max_active, 1)

    async def test_stop_ends_task_and_forbids_restart(self):
        recorder = _Recorder()
        timer = AsyncPeriodicTimer(LONG_PERIOD, recorder, name='t', sanity=deadline_sanity(), quantum=QUANTUM)
        handle = timer.start(asyncio.get_running_loop())
        timer.stop()
        await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertFalse(timer.is_running())
        self.assertEqual(recorder.calls, [])
        with self.assertRaises(RuntimeError):
            timer.start(asyncio.get_running_loop())

    async def test_callback_error_goes_to_on_error_and_timer_lives(self):
        errors = []
        fired = AsyncAutoResetEvent(name='fired')

        async def failing(woken):
            fired.set()
            raise ValueError('раз')

        timer = AsyncPeriodicTimer(LONG_PERIOD, failing, name='t', sanity=deadline_sanity(), quantum=QUANTUM,
                                   on_error=errors.append)
        timer.start(asyncio.get_running_loop())
        timer.poke()
        await fired.wait(deadline_sanity(), QUANTUM)
        timer.poke()
        await fired.wait(deadline_sanity(), QUANTUM)
        self.assertTrue(timer.is_running())
        await asyncio.sleep(0)
        self.assertEqual([type(e) for e in errors], [ValueError, ValueError])
        timer.stop()
        await self._stopped(timer)

    async def test_callback_error_without_on_error_kills_task_loudly(self):
        async def failing(woken):
            raise ValueError('громко')

        timer = AsyncPeriodicTimer(LONG_PERIOD, failing, name='t', sanity=deadline_sanity(), quantum=QUANTUM)
        handle = timer.start(asyncio.get_running_loop())
        timer.poke()
        with self.assertRaises(ValueError):
            await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertFalse(timer.is_running())

    async def test_sanity_no_stops_timer_itself(self):
        """`sanity` = «нет» между квантами: таймер останавливается сам, без ошибки — это конец мира, не дедлок."""
        recorder = _Recorder()
        alive = [True]
        timer = AsyncPeriodicTimer(LONG_PERIOD, recorder, name='t', sanity=lambda: alive[0], quantum=QUANTUM)
        handle = timer.start(asyncio.get_running_loop())
        alive[0] = False
        await handle.result_async(deadline_sanity(), QUANTUM)
        self.assertTrue(timer.is_stopped())
        self.assertEqual(recorder.calls, [])

    async def test_constructor_gates(self):
        async def ok(woken):
            return None

        def sync_callback(woken):
            return None
        with self.assertRaises(ValueError):
            AsyncPeriodicTimer(0, ok, name='t', sanity=deadline_sanity())
        with self.assertRaises(TypeError):
            AsyncPeriodicTimer(1.0, sync_callback, name='t', sanity=deadline_sanity())
        with self.assertRaises(TypeError):
            AsyncPeriodicTimer(1.0, ok, name='t', sanity=None)
        with self.assertRaises(TypeError):
            AsyncPeriodicTimer(1.0, ok, name='', sanity=deadline_sanity())

    async def _stopped(self, timer):
        await timer.handle.result_async(deadline_sanity(), QUANTUM)
        self.assertFalse(timer.is_running())
