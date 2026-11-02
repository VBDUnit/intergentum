# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Воскрешение тел и состояние модулей при загрузке (ТЗ 1.15 §3 «1.15в» п.6–7, 11; записка §8.4; арх 060, 090 §3):
тело у каждой инструментальной активности, спец-корутина для тула без владельца, функция-проверка через подмену
события, обрыв по секретному аргументу, ждун комнаты, джиттер, `restore_state` под замком по режиму, флаг загрузки,
счётчики таймаутов."""
import asyncio

from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.snapshots import LoadParams, TOOL_ACTIVITY_RESTORING
from kernel.tools import OUTCOME_ERROR, SECRET_PLACEHOLDER
from tests.contract.kernel.snapshots._support import (DEADLINE, SnapshotsAsyncContractCase, as_module, module_state,
                                                       world_view)
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED

SET = 'restore'
RESTORE_SILENCE = ('snapshots.combinatorial_load',)


async def allow():
    return True


class _ResurrectionMixin:
    async def running(self, kernel):
        return {record.activity_id: record for record in kernel.tools.kernel_get_running_tools_atomic()}

    async def world_with_tools(self, kernel):
        """Комната; в ней тулы `snap_hold`, `snap_secret` (секрет), `snap_checked` (с функцией-проверкой)."""
        room_id, root_id = self.room(kernel)
        hold = self.launch(kernel, root_id, 'snap_hold')
        secret = self.launch(kernel, root_id, 'snap_secret', (('user', 'bob'), ('password', 'hunter2')))
        checked = self.launch(kernel, root_id, 'snap_checked', launch_check=allow)
        await self.wait_for(lambda: len(module_state('snap_restore').BODY_RUNS) >= 3)
        return room_id, root_id, hold, secret, checked


class ResurrectionTest(_ResurrectionMixin, SnapshotsAsyncContractCase):
    async def test_every_tool_activity_gets_a_body(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        room_id, root_id, hold, secret, checked = await self.world_with_tools(kernel)
        frame = self.snapshot_i(kernel)
        record = kernel.activities.kernel_get_activity_info_atomic(secret)
        self.assertEqual(dict(record.arguments)['password'], SECRET_PLACEHOLDER['en'], 'секрет в записи — заглушка')
        finished = self.collect(kernel, TOOL_FINISHED)
        state.BODY_RUNS.clear()
        outcome = await self.load_world(kernel, frame)
        self.assertEqual(outcome.bodies, 3, 'три тела воскрешены, ждун комнаты — отдельно')
        await self.wait_for(lambda: len(state.BODY_RUNS) >= 3)
        kinds = {run[1]: run[2] for run in state.BODY_RUNS}
        self.assertEqual(kinds, {'snap_hold': 'continue', 'snap_secret': 'abort', 'snap_checked': 'restart'})
        self.assertEqual({run[3] for run in state.BODY_RUNS}, {False}, 'в воскрешённых телах флаг загрузки ложь')
        self.assertEqual({run[5] for run in state.BODY_RUNS}, {'snap_restore'}, 'идентичность тела — владелец')
        calls = {call[1]: call for call in state.TOOL_RESTORE_CALLS}
        self.assertEqual(set(calls), {'snap_hold', 'snap_secret', 'snap_checked'})
        self.assertEqual(calls['snap_hold'][2], {'step': 1}, 'состояние тула из кадра')
        self.assertTrue(all(call[4] and call[5] for call in calls.values()), 'под замком, во время загрузки')
        self.assertEqual(state.CHECK_CALLS, [True], 'функция-проверка возвращена подменой и позвана до тела')
        await self.wait_gone(kernel, secret)
        self.assertFalse(kernel.activities.kernel_activity_exists_atomic(secret), 'обрыв завершил активность')
        self.assertEqual([payload.outcome for payload in finished if payload.activity_id == secret], ['result'])
        running = await self.running(kernel)
        self.assertEqual({running[hold].tool_name, running[checked].tool_name}, {'snap_hold', 'snap_checked'})
        self.assertIn(room_id, running, 'ждун комнаты переподвешен')
        self.assert_no_warnings(kernel, allowed=RESTORE_SILENCE)

    async def test_tool_without_owner_gets_the_kernel_coroutine(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        room_id, root_id = self.room(kernel)
        hold = self.launch(kernel, root_id, 'snap_hold')
        await self.wait_for(lambda: len(module_state('snap_restore').BODY_RUNS) >= 1)
        frame = self.snapshot_i(kernel)
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)

        orphaned = self.make_snapshot_kernel()
        finished = self.collect(orphaned, TOOL_FINISHED)
        await self.load_world(orphaned, frame)
        await self.wait_gone(orphaned, hold)
        done = [payload for payload in finished if payload.activity_id == hold]
        self.assertEqual([payload.outcome for payload in done], [OUTCOME_ERROR])
        self.assertIn('snap_restore', done[0].error_text, 'ошибка называет модуль-владельца')
        self.assertIn('snap_hold', done[0].error_text)
        self.assertTrue(self.notifications(orphaned, 'snapshots.restore_owner_missing', SEVERITY_WARNING))
        self.assertTrue(orphaned.activities.kernel_activity_exists_atomic(root_id), 'корневая живёт дальше')

    async def test_check_not_returned_aborts_the_activity(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        room_id, root_id = self.room(kernel)
        checked = self.launch(kernel, root_id, 'snap_checked', launch_check=allow)
        await self.wait_for(lambda: len(state.BODY_RUNS) >= 1)
        frame = self.snapshot_i(kernel)
        state.GIVE_CHECK = False
        seen = self.collect(kernel, TOOL_ACTIVITY_RESTORING)
        finished = self.collect(kernel, TOOL_FINISHED)
        state.BODY_RUNS.clear()
        await self.load_world(kernel, frame)
        self.assertEqual([(p.activity_id, p.tool_name, p.owner, p.launch_check) for p in seen if p.launch_checked],
                         [(checked, 'snap_checked', 'snap_restore', None)])
        await self.wait_gone(kernel, checked)
        done = [payload for payload in finished if payload.activity_id == checked]
        self.assertEqual([payload.outcome for payload in done], [OUTCOME_ERROR])
        self.assertEqual(state.BODY_RUNS, [], 'тело модуля не вызывалось')
        self.assertTrue(self.notifications(kernel, 'snapshots.restore_check_missing', SEVERITY_WARNING))

    async def test_restored_body_can_be_wrapped_by_a_subscriber(self):
        """Я2 ТЗ `module_compress`: событие «восстанавливается» несёт тело владельца подменяемым — подписчик отдаёт
        обёртку, ядро запускает её; зачем — ядру неважно. Событие — у каждой воскрешаемой активности."""
        from kernel.events import HandlerResult
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        _room_id, root_id = self.room(kernel)
        hold = self.launch(kernel, root_id, 'snap_hold')
        await self.wait_for(lambda: len(state.BODY_RUNS) >= 1)
        frame = self.snapshot_i(kernel)
        wrapped = []

        def wrap(payload):
            if payload.activity_id != hold:
                return None
            original = payload.body

            async def wrapper():
                wrapped.append(payload.activity_id)
                return await original()
            return HandlerResult.substitute(body=wrapper)
        self.subscribe(kernel, TOOL_ACTIVITY_RESTORING, wrap, module='wrapper')
        state.BODY_RUNS.clear()
        await self.load_world(kernel, frame)
        await self.wait_for(lambda: wrapped and state.BODY_RUNS)
        self.assertEqual(wrapped, [hold])
        self.assertEqual([run[1] for run in state.BODY_RUNS], ['snap_hold'], 'обёртка позвала тело владельца')

    async def test_invalid_body_from_module_is_an_error_not_a_crash(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        room_id, root_id = self.room(kernel)
        hold = self.launch(kernel, root_id, 'snap_hold')
        await self.wait_for(lambda: len(state.BODY_RUNS) >= 1)
        frame = self.snapshot_i(kernel)
        finished = self.collect(kernel, TOOL_FINISHED)
        state.BODY_OVERRIDE = 'not a coroutine function'
        await self.load_world(kernel, frame)
        await self.wait_gone(kernel, hold)
        self.assertEqual([payload.outcome for payload in finished if payload.activity_id == hold], [OUTCOME_ERROR])
        self.assertTrue(self.notifications(kernel, 'snapshots.restore_body_invalid', SEVERITY_ERROR))

    async def test_jitter_spreads_starts_without_holding_the_lock(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        room_id, root_id = self.room(kernel)
        total = 150
        for _ in range(total):
            self.launch(kernel, root_id, 'snap_hold')
        await self.wait_for(lambda: len(state.BODY_RUNS) >= total)
        frame = self.snapshot_i(kernel)
        state.BODY_RUNS.clear()
        params = LoadParams(jitter_threshold=100, jitter_factor=0.02)
        materialized = await self.materialize(kernel, frame, params=params)
        started = kernel.acts.kernel_get_act_atomic('sys.time.monotonic').run().value
        self.set_snapshot(kernel, materialized, params)
        held = kernel.acts.kernel_get_act_atomic('sys.time.monotonic').run().value - started
        self.assertLess(held, 1.0, 'атомарная операция тела не ждёт')
        await self.wait_for(lambda: len(state.BODY_RUNS) >= total, seconds=DEADLINE)
        starts = sorted(run[4] for run in state.BODY_RUNS)
        self.assertGreater(starts[-1] - starts[0], 0.05, 'тела свыше порога стартуют вразброс')
        self.assertLess(starts[99] - starts[0], starts[-1] - starts[0], 'первые сто — без задержки')
        self.assertEqual(len(await self.running(kernel)), total + 1)

    async def test_restore_state_under_lock_by_mode(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        state.COUNT = 7
        frame = self.snapshot_i(kernel)
        state.COUNT = 0
        params = LoadParams(module_state='skip')
        await self.load_world(kernel, frame, params=params)
        self.assertEqual(state.RESTORE_CALLS, [], 'режим «не грузить» — функция не зовётся')
        self.assertEqual(state.COUNT, 0)
        await self.load_world(kernel, frame)
        self.assertEqual(len(state.RESTORE_CALLS), 1)
        i_state, p_list, received, under_lock, loading = state.RESTORE_CALLS[0]
        self.assertEqual((i_state['count'], p_list, under_lock, loading), (7, (), True, True))
        self.assertIsInstance(received, LoadParams)
        self.assertEqual(state.COUNT, 7)

    async def test_restore_state_receives_the_tail(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        context = self.context(kernel, notifications=False)
        state.COUNT = 1
        base = context.capture_frame()
        state.COUNT = 3
        first = context.try_capture_p_frame()
        state.COUNT = 4
        second = context.try_capture_p_frame()
        self.release(kernel, context)
        state.COUNT = 0
        await self.load_world(kernel, base, (first, second))
        self.assertEqual(state.RESTORE_CALLS[-1][1], ({'delta': 2}, {'delta': 1}))
        self.assertEqual(state.COUNT, 4)

    async def test_resurrected_module_bodies_wait_for_the_resume(self):
        """Загрузка — движок, идёт под паузой; воскрешённые тела модулей и их функции-проверки — мир: на паузе не
        начинаются, после снятия идут (ТЗ 1.15з §2.4; вердикт 3)."""
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        await self.world_with_tools(kernel)
        frame = self.snapshot_i(kernel)
        state.BODY_RUNS.clear()
        checks = len(state.CHECK_CALLS)
        kernel.globals.kernel_pause_world_atomic()
        try:
            outcome = await self.load_world(kernel, frame)
            self.assertEqual(outcome.bodies, 3, 'загрузка на паузе прошла целиком')
            await asyncio.sleep(0.4)
            self.assertEqual(state.BODY_RUNS, [], 'на паузе воскрешённые тела не начинаются')
            self.assertEqual(len(state.CHECK_CALLS), checks, 'и функции-проверки тоже')
        finally:
            kernel.globals.kernel_resume_world_atomic()
        self.assertTrue(await self.wait_for(lambda: len(state.BODY_RUNS) >= 3), 'после снятия тела пошли')

    async def test_timeout_counters_are_restored(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        room_id, root_id = self.room(kernel)
        timed = self.launch(kernel, root_id, 'snap_timed')
        await self.wait_for(lambda: dict(kernel.tools.timeout_counters()).get(timed, 0) >= 2)
        kernel.globals.kernel_pause_world_atomic()
        try:
            ticks = dict(kernel.tools.timeout_counters())[timed]
            frame = self.snapshot_i(kernel)
            await self.load_world(kernel, frame)
            self.assertEqual(dict(kernel.tools.timeout_counters())[timed], ticks, 'отсчёт продолжается с места')
        finally:
            kernel.globals.kernel_resume_world_atomic()

    async def test_room_waiter_finishes_room_after_restore(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        room_id, root_id = self.room(kernel)
        inner_room, inner_root = self.room(kernel, emitter=root_id)
        frame = self.snapshot_i(kernel)
        await self.load_world(kernel, frame)
        self.assertEqual(world_view(self.snapshot_i(kernel)).keys(), world_view(frame).keys())
        with as_module('tester'):
            kernel.activities.kernel_finish_activity_atomic(inner_root)
        await self.wait_gone(kernel, inner_room)
        self.assertTrue(kernel.activities.kernel_activity_exists_atomic(root_id))


#: Журнал тела с медленным финалом (наложение старого и нового исполнения при замещении мира).
SLOW_LOG = []


async def slow_finally(**kwargs):
    """Первый запуск тула с флагом: при отмене не сразу уходит — доживает в `finally` (сокет закрывается не мгновенно)."""
    SLOW_LOG.append('started')
    try:
        while True:
            await asyncio.sleep(0.02)
    finally:
        await asyncio.sleep(0.3)
        SLOW_LOG.append('old_finished')


class PauseAwareResurrectionTest(_ResurrectionMixin, SnapshotsAsyncContractCase):
    """Воскрешение тулов с флагом `pause_aware` на паузе (арх 044 §7г; решение владельца 30.10): тело стартует сразу,
    без флага — ждёт снятия; флаг — из текущей регистрации тула, у тела-обёртки и под джиттером — тот же."""

    HOLD = 0.4

    def flagged(self, name='snap_aware', body=None, pause_aware=True):
        from modules.snap_restore.tools import bodies
        ctx = module_state('snap_restore').CTX
        return ctx.kernel_register_tool_atomic(name, body or bodies.hold, bodies.HOLD_DESCRIPTION, (),
                                               default_timeout=0, pause_aware=pause_aware)

    def names(self, state):
        return [run[1] for run in state.BODY_RUNS]

    async def paused_load(self, kernel, frame, params=None):
        kernel.globals.kernel_pause_world_atomic()
        self.addCleanup(kernel.globals.kernel_resume_world_atomic)
        return await self.load_world(kernel, frame, params=params)

    async def test_a_flagged_tool_resurrected_on_pause_starts_at_once(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        self.assertIs(self.flagged().pause_aware, True, 'флаг прошёл дверью контекста модуля')
        _room_id, root_id = self.room(kernel)
        self.launch(kernel, root_id, 'snap_aware')
        self.launch(kernel, root_id, 'snap_hold')
        await self.wait_for(lambda: len(state.BODY_RUNS) >= 2)
        frame = self.snapshot_i(kernel)
        state.BODY_RUNS.clear()
        await self.paused_load(kernel, frame)
        self.assertTrue(await self.wait_for(lambda: 'snap_aware' in self.names(state), 2.0),
                        'тул с флагом стартовал на паузе')
        await asyncio.sleep(self.HOLD)
        self.assertEqual(self.names(state), ['snap_aware'], 'тул без флага на паузе держится')
        kernel.globals.kernel_resume_world_atomic()
        self.assertTrue(await self.wait_for(lambda: 'snap_hold' in self.names(state), 2.0), 'после снятия пошёл')

    async def test_jitter_does_not_hold_a_flagged_tool(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        self.flagged()
        _room_id, root_id = self.room(kernel)
        self.launch(kernel, root_id, 'snap_aware')
        await self.wait_for(lambda: state.BODY_RUNS)
        frame = self.snapshot_i(kernel)
        state.BODY_RUNS.clear()
        await self.paused_load(kernel, frame, LoadParams(jitter_threshold=0, jitter_factor=0.001))
        self.assertTrue(await self.wait_for(lambda: 'snap_aware' in self.names(state), 2.0),
                        'обёртка джиттера не держит: флаг — у записи исполнения, не у тела')

    async def test_a_body_wrapped_by_a_subscriber_starts_on_pause(self):
        from kernel.events import HandlerResult
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        self.flagged()
        _room_id, root_id = self.room(kernel)
        aware = self.launch(kernel, root_id, 'snap_aware')
        await self.wait_for(lambda: state.BODY_RUNS)
        frame = self.snapshot_i(kernel)
        wrapped = []

        def wrap(payload):
            if payload.activity_id != aware:
                return None
            original = payload.body

            async def wrapper():
                wrapped.append(payload.activity_id)
                return await original()
            return HandlerResult.substitute(body=wrapper)
        self.subscribe(kernel, TOOL_ACTIVITY_RESTORING, wrap, module='wrapper')
        state.BODY_RUNS.clear()
        await self.paused_load(kernel, frame)
        self.assertTrue(await self.wait_for(lambda: wrapped and state.BODY_RUNS, 2.0),
                        'флаг принадлежит тулу: подменённое тело стартует так же')

    async def test_the_flag_is_taken_from_the_current_registration(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        self.flagged()
        _room_id, root_id = self.room(kernel)
        aware = self.launch(kernel, root_id, 'snap_aware')
        await self.wait_for(lambda: state.BODY_RUNS)
        frame = self.snapshot_i(kernel)
        with as_module('tester'):
            await kernel.activities.kernel_delete_activity_async(aware)
        with as_module('snap_restore'):
            kernel.tools.kernel_delete_tool_atomic('snap_aware')
        self.flagged(pause_aware=False)
        state.BODY_RUNS.clear()
        await self.paused_load(kernel, frame)
        await asyncio.sleep(self.HOLD)
        self.assertEqual(state.BODY_RUNS, [], 'в снимке тул был с флагом, в регистрации — без: держится')

    async def test_a_flagged_room_root_restarts_on_pause_with_its_room(self):
        from kernel.entities.activity import ToolLaunchParams
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        self.flagged()
        room_id = state.CTX.kernel_create_tool_room_atomic(None, ToolLaunchParams('snap_aware', ()), 'local')
        await self.wait_for(lambda: state.BODY_RUNS)
        frame = self.snapshot_i(kernel)
        state.BODY_RUNS.clear()
        await self.paused_load(kernel, frame)
        self.assertTrue(await self.wait_for(lambda: 'snap_aware' in self.names(state), 2.0),
                        'корень комнаты с флагом стартовал на паузе')
        running = await self.running(kernel)
        self.assertIn(room_id, running, 'ждун комнаты жив')
        self.assertTrue(kernel.activities.kernel_activity_exists_atomic(room_id), 'комната жива')

    async def test_the_old_body_finishing_late_does_not_kill_the_new_one(self):
        kernel = self.make_snapshot_kernel()
        self.load(kernel, SET)
        state = module_state('snap_restore')
        SLOW_LOG.clear()
        self.flagged('snap_slow', slow_finally)
        _room_id, root_id = self.room(kernel)
        slow = self.launch(kernel, root_id, 'snap_slow')
        await self.wait_for(lambda: SLOW_LOG)
        frame = self.snapshot_i(kernel)
        state.BODY_RUNS.clear()
        await self.paused_load(kernel, frame)
        self.assertTrue(await self.wait_for(lambda: 'snap_slow' in self.names(state), 2.0))
        self.assertNotIn('old_finished', SLOW_LOG, 'новое тело стартовало, пока старое ещё в finally')
        self.assertTrue(await self.wait_for(lambda: 'old_finished' in SLOW_LOG, 2.0))
        await asyncio.sleep(0.1)
        self.assertTrue(kernel.activities.kernel_activity_exists_atomic(slow), 'финал старого не снёс активность')
        running = await self.running(kernel)
        self.assertIn(slow, running, 'запись нового исполнения жива')
