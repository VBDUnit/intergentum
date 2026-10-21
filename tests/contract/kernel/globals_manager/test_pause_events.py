# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""События «взяли паузу» и «сняли паузу» (ТЗ TZ_kernel_pause_events; вердикт 12 к отчёту 2.2; арх 040 §5.1).

- `world_paused_atomic` / `world_resumed_atomic` — под замком, без вето; нагрузка: новое состояние и источник;
- своё изменение — событие сразу, `source = own`; изменение соседа по сегменту — наблюдателем не позже периода опроса,
  `source = neighbor`; повтор без перехода — без события;
- порядок переходов — порядок событий (все наблюдения под замком ядра).
"""
import asyncio

from kernel.events import FORM_SYNC, HandlerResult
from kernel.globals import PAUSE_SOURCE_NEIGHBOR, PAUSE_SOURCE_OWN, WORLD_PAUSED, WORLD_RESUMED
from tests._support import world
from tests._support.frames import as_module
from tests.contract.kernel.globals_manager._support import Child, GlobalsAsyncContractCase
from tests.contract.kernel.globals_manager.test_pause_doors import POLL, child_result


class PauseEventsTest(GlobalsAsyncContractCase):
    def setUp(self):
        super().setUp()
        self.seen = []

    def kernel_with_watch(self, handler=None):
        kernel = self.make_globals_kernel(globals_pause_poll_period=POLL)

        def keep(event):
            def handler_of(payload):
                self.seen.append((event, payload.paused, payload.source))
                return handler(kernel, payload) if handler is not None else None
            return handler_of
        with as_module('watcher'):
            for event in (WORLD_PAUSED, WORLD_RESUMED):
                kernel.events.kernel_subscribe_atomic(event, keep(event), FORM_SYNC)
        return kernel

    async def test_own_pause_and_resume_are_one_event_each(self):
        manager = self.kernel_with_watch().globals
        manager.kernel_pause_world_atomic()
        manager.kernel_pause_world_atomic()                       # уже стоим — перехода нет
        self.assertTrue(manager.kernel_is_world_paused_atomic())  # точное чтение — тоже не переход
        manager.kernel_resume_world_atomic()
        manager.kernel_resume_world_atomic()
        self.assertEqual(self.seen, [(WORLD_PAUSED, True, PAUSE_SOURCE_OWN), (WORLD_RESUMED, False, PAUSE_SOURCE_OWN)])

    async def test_the_handler_runs_under_the_lock(self):
        flags = []
        kernel = self.kernel_with_watch(lambda kernel, payload: flags.append(
            kernel.globals.kernel_is_world_paused_atomic()))
        kernel.globals.kernel_pause_world_atomic()
        kernel.globals.kernel_resume_world_atomic()
        self.assertEqual(flags, [True, False], 'обработчик видит уже новое состояние; атомарная из него — каскад')

    async def test_a_veto_does_not_undo_the_transition(self):
        kernel = self.kernel_with_watch(lambda kernel, payload: HandlerResult.veto('не хочу'))
        kernel.globals.kernel_pause_world_atomic()
        self.assertTrue(kernel.globals.kernel_is_world_paused_atomic(), 'событие без вето: факт, не просьба')
        kernel.globals.kernel_resume_world_atomic()

    async def test_a_neighbor_pause_and_resume_are_seen_within_a_poll_period(self):
        kernel = self.kernel_with_watch()
        segment = kernel.globals.segment_name
        self.assertTrue(await child_result(Child(self, segment, 'pause_world').start()))
        paused_at = world.monotonic()
        ok = await self.wait_seen(1)
        self.assertTrue(ok, 'пауза соседа замечена наблюдателем')
        self.assertLess(world.monotonic() - paused_at, POLL * 6)
        self.assertTrue(await child_result(Child(self, segment, 'resume_world').start()))
        ok = await self.wait_seen(2)
        self.assertTrue(ok, 'снятие соседом замечено наблюдателем')
        self.assertEqual(self.seen, [(WORLD_PAUSED, True, PAUSE_SOURCE_NEIGHBOR),
                                     (WORLD_RESUMED, False, PAUSE_SOURCE_NEIGHBOR)])

    async def wait_seen(self, count, seconds=5.0):
        deadline = world.monotonic() + seconds
        while len(self.seen) < count and world.monotonic() < deadline:
            await asyncio.sleep(POLL / 5)
        return len(self.seen) >= count
