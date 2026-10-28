# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сторож настроек при остановке (ТЗ `TZ_kernel_settings_storage_and_timers` §5 п.1): такт, начатый до остановки,
не должен идти дальше после того, как сторож закрыл своё наблюдение, — ни актов наблюдения после закрытия, ни
реакции на изменения, ни доклада о падении такта."""
import asyncio
import unittest

from kernel.acts import names as act_names
from kernel.modules.settings_watch import SettingsWatcher
from sync.os_world import os_world

PERIOD_MS = 20
WAIT_S = 10


class _Value:
    def __init__(self, value):
        self.value = value


class _Act:
    def __init__(self, name, log, state):
        self._name, self._log, self._state = name, log, state

    def run(self, *args):
        if self._state['finished']:
            raise RuntimeError(f'акт {self._name} после закрытия наблюдения')
        self._log.append(self._name)
        if self._name == act_names.WATCH_FINISH_ACT_NAME:
            self._state['finished'] = True
        if self._name == act_names.WATCH_BEGIN_ACT_NAME:
            return _Value('talon')
        if self._name == act_names.WATCH_NEXT_ACT_NAME:
            return _Value(tuple(self._state['paths']))
        return _Value(None)


class _Acts:
    def __init__(self, log, state):
        self._log, self._state = log, state

    def kernel_get_act_atomic(self, name):
        return _Act(name, self._log, self._state)


class _Settings:
    kernel_clock_period_ms = PERIOD_MS


class _Kernel:
    def __init__(self, log, state):
        self.settings = _Settings()
        self.acts = _Acts(log, state)

    def is_alive(self):
        return True


class _Files:
    """Первое чтение застревает до ворот — такт «в полёте»."""

    def __init__(self):
        self.entered = asyncio.Event()
        self.gate = asyncio.Event()

    async def read_bytes_async(self, path):
        self.entered.set()
        await self.gate.wait()
        return b'a = 2\n'


class SettingsWatcherShutdownTest(unittest.IsolatedAsyncioTestCase):
    async def test_a_tick_in_flight_does_not_outlive_the_stop(self):
        log, notes, changes = [], [], []
        state = {'finished': False, 'paths': ('one.toml', 'two.toml')}
        files = _Files()

        async def on_change(target, values, previous):
            changes.append(target)

        watcher = SettingsWatcher(_Kernel(log, state), files, on_change,
                                  lambda severity, code, text: notes.append(code), clock=os_world().monotonic)
        watcher.bind_acts()
        watcher.watch('one.toml', 'one', {'a': 1})
        watcher.watch('two.toml', 'two', {'a': 1})
        watcher.start(asyncio.get_running_loop())
        await asyncio.wait_for(files.entered.wait(), WAIT_S)
        await asyncio.wait_for(watcher.stop_async(), WAIT_S)
        files.gate.set()
        for _ in range(10):
            await asyncio.sleep(PERIOD_MS / 1000)
        self.assertEqual(log[-1], act_names.WATCH_FINISH_ACT_NAME, f'после закрытия наблюдения актов нет: {log}')
        self.assertEqual(changes, [], 'реакции на изменения после остановки нет')
        self.assertEqual(notes, [], 'такт не падал')


if __name__ == '__main__':
    unittest.main()
