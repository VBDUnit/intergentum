# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.13 §4 п.8–10: автоснятие по журналу в обратном порядке; события жизненного цикла; `kernel_shutdown_async` —
выгрузка в обратном порядке, остановка живых тел с причиной `unloaded`, дедлайн, пул, `_shutdown_async`, код выхода."""
import asyncio

from kernel.entities.activity import ToolLaunchParams
from kernel.modules import (ALL_MODULES_LOADED, MODULE_LOADED, MODULE_LOADING, MODULE_UNLOADED, MODULE_UNLOADING,
                            STATE_UNLOADED, SYSTEM_SHUTTING_DOWN)
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from tests.contract.kernel.modules_manager._support import (ModulesAsyncContractCase, ModulesContractCase, as_module,
                                                            journal, module_state)
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED
from tests._support import world
from tests.contract.sync._support import DEADLINE

EVENTS = (MODULE_LOADING, MODULE_LOADED, MODULE_UNLOADING, MODULE_UNLOADED, ALL_MODULES_LOADED, SYSTEM_SHUTTING_DOWN)


class EventsTest(ModulesContractCase):
    def _collect(self, kernel):
        seen = []
        for event in EVENTS:
            self.subscribe(kernel, event, lambda payload, event=event: seen.append(
                (event, getattr(payload, 'module', None) or tuple(payload.modules))))
        return seen

    def test_load_events_in_order_and_all_loaded_once(self):
        kernel = self.make_modules_kernel()
        seen = self._collect(kernel)
        self.load(kernel, 'events')
        self.assertEqual(seen, [(MODULE_LOADING, 'ev_first'), (MODULE_LOADED, 'ev_first'),
                                (MODULE_LOADING, 'ev_second'), (MODULE_LOADED, 'ev_second'),
                                (ALL_MODULES_LOADED, ('ev_first', 'ev_second'))])
        self.assertEqual(journal.LOADED, ['ev_first', 'ev_second'])

    def test_all_loaded_fires_with_zero_modules(self):
        kernel = self.make_modules_kernel()
        seen = self._collect(kernel)
        self.load(kernel, 'no_main')
        self.assertIn((ALL_MODULES_LOADED, ('plain_one',)), seen)
        kernel2 = None
        kernel.shutdown()
        kernel2 = self.make_modules_kernel()
        seen2 = self._collect(kernel2)
        self.load(kernel2, 'bad_manifest')
        self.assertEqual(seen2, [(ALL_MODULES_LOADED, ())])

    def test_handler_sees_the_loaded_modules(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'leaky')
        self.assertEqual(module_state('leaky').SEEN[-1], ('leaky',))


class UnloadTest(ModulesAsyncContractCase):
    async def test_leftovers_are_removed_in_reverse_journal_order(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'leaky')
        with as_module('nobody'):
            self.assertTrue(kernel.tools.kernel_tool_exists_atomic('leaky_noop'))
            self.assertTrue(kernel.acts.kernel_act_exists_atomic('leaky.probe.read'))
            self.assertTrue(kernel.rules.kernel_assertion_exists_atomic('leaky.is_ok'))
            self.assertTrue(kernel.multimodal.kernel_effector_exists_atomic('analyzer_leaky_size'))
            self.assertTrue(kernel.events.kernel_event_kind_exists_atomic('leaky_thing_happened_atomic'))
        removed = []
        self.subscribe(kernel, MODULE_UNLOADED, lambda payload: removed.append(payload.module))
        code = await asyncio.wait_for(kernel.kernel_shutdown_async(0), DEADLINE)
        self.assertEqual(code, 0)
        self.assertEqual(removed, ['leaky'])
        self.assertEqual(journal.LOADED[-1], 'leaky:unload')
        auto = [str(n.payload) for n in self.notifications(kernel, 'modules.registration_auto_removed', SEVERITY_WARNING)]
        self.assertEqual(len(auto), 7, auto)
        order = ['subscription', 'tool', 'public_function', 'effector', 'assertion', 'act', 'event_kind']
        for text, kind in zip(auto, order):
            self.assertIn(kind, text, 'обратный порядок журнала')
        self.assertEqual(self.notifications(kernel, 'modules.journal_gap'), ())

    async def test_live_tool_is_stopped_with_the_unloaded_note_and_unload_runs_after(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'tooled')
        room_id, root_id = self.room(kernel)
        with as_module('tooled'):
            activity_id = kernel.activities.kernel_create_tool_activity_atomic(root_id, ToolLaunchParams('sleeper', ()))
        finished = []
        self.subscribe(kernel, TOOL_FINISHED, lambda payload: finished.append(payload))
        await asyncio.sleep(0.05)
        self.assertTrue(kernel.activities.kernel_activity_exists_atomic(activity_id))
        await asyncio.wait_for(kernel.kernel_shutdown_async(3), DEADLINE)
        self.assertEqual([p.stop_reason for p in finished if p.activity_id == activity_id], ['unloaded'])
        self.assertTrue(module_state('tooled').UNLOADED, 'unload позван после остановки тулов')
        self.assertEqual(kernel.exit_code, 3)
        self.assertFalse(kernel.is_alive())

    async def test_shutdown_is_first_come_and_others_wait(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'events')
        seen = []
        self.subscribe(kernel, SYSTEM_SHUTTING_DOWN, lambda payload: seen.append(payload.exit_code))
        self.subscribe(kernel, MODULE_UNLOADING, lambda payload: seen.append(payload.module))
        first = asyncio.ensure_future(kernel.kernel_shutdown_async(5))
        second = asyncio.ensure_future(kernel.kernel_shutdown_async(9))
        codes = await asyncio.wait_for(asyncio.gather(first, second), DEADLINE)
        self.assertEqual(codes, [5, 5])
        self.assertEqual(seen, [5, 'ev_second', 'ev_first'], 'событие первым, выгрузка — в обратном порядке загрузки')
        self.assertEqual(journal.LOADED[-2:], ['unload:ev_second', 'unload:ev_first'])
        self.assertTrue(kernel.shutdown_completed.is_set())
        for name in ('ev_first', 'ev_second'):
            self.assertEqual([m.state for m in kernel.modules.kernel_get_modules_atomic() if m.name == name],
                             [STATE_UNLOADED])

    async def test_pool_and_subsystems_are_closed_in_reverse_order_of_start(self):
        """Порядок остановки подсистем наблюдается штатно: `shutdown_order()` — обратный `start_order()`; асинхронная
        фаза идёт по тому же `reversed(start_order)` (`kernel_shutdown_async`), отдельного признака у неё нет."""
        kernel = self.make_modules_kernel()
        self.load(kernel, 'no_main')
        started = kernel.start_order()
        self.assertTrue(started)
        self.assertEqual(kernel.shutdown_order(), (), 'до остановки порядок остановки пуст')
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        self.assertEqual(kernel.shutdown_order(), tuple(reversed(started)))
        self.assertTrue(kernel.multimodal.pool.is_closed)

    async def test_a_failing_async_hook_still_finalizes_the_kernel_and_the_waiting_caller_gets_code_1(self):
        """ТЗ 1.15ж, пакет 1.13 (S-01, S-02): победитель упал посреди асинхронной финализации — ядро всё равно
        финализировано (`shutdown()`), исключение — победителю, ждущий получает код 1, `is_alive()` ложь."""
        kernel = self.make_modules_kernel()
        self.load(kernel, 'no_main')

        async def failing_hook():
            raise RuntimeError('пул не погас (1992)')
        kernel.subsystem('multimodal')._shutdown_async = failing_hook
        first = asyncio.ensure_future(kernel.kernel_shutdown_async(0))
        await asyncio.sleep(0)
        second = asyncio.ensure_future(kernel.kernel_shutdown_async(9))
        with self.assertRaises(RuntimeError) as caught:
            await asyncio.wait_for(first, DEADLINE)
        self.assertIn('1992', str(caught.exception))
        self.assertEqual(await asyncio.wait_for(second, DEADLINE), 1, 'ждущий получает код ошибки, не переданный 0')
        self.assertEqual(kernel.exit_code, 1)
        self.assertFalse(kernel.is_alive(), 'ядро финализировано несмотря на падение')
        self.assertTrue(kernel.shutdown_completed.is_set())

    async def test_a_failing_async_hook_keeps_a_nonzero_requested_code(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'no_main')

        async def failing_hook():
            raise RuntimeError('пул не погас (0905)')
        kernel.subsystem('multimodal')._shutdown_async = failing_hook
        with self.assertRaises(RuntimeError):
            await asyncio.wait_for(kernel.kernel_shutdown_async(5), DEADLINE)
        self.assertEqual(await asyncio.wait_for(kernel.kernel_shutdown_async(9), DEADLINE), 5)
        self.assertFalse(kernel.is_alive())

    async def test_unload_deadline_warns_and_proceeds(self):
        kernel = self.make_modules_kernel(modules_unload_timeout=0.1)
        self.load(kernel, 'tooled')
        room_id, root_id = self.room(kernel)
        with as_module('tooled'):
            stubborn = kernel.activities.kernel_create_tool_activity_atomic(root_id, ToolLaunchParams('stubborn', ()))
        await asyncio.sleep(0.02)
        self.assertTrue(kernel.activities.kernel_activity_exists_atomic(stubborn))
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        self.assertEqual(len(self.notifications(kernel, 'modules.unload_timeout', SEVERITY_WARNING)), 1)
        self.assertTrue(module_state('tooled').UNLOADED, 'unload позван и после дедлайна')
        self.assertFalse(kernel.is_alive())

    async def test_sync_shutdown_with_loaded_modules_warns(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'events')
        kernel.shutdown()
        self.assertEqual(len(self.notifications(kernel, 'modules.shutdown_without_unload', SEVERITY_WARNING)), 1)


class PrepareUnloadTest(ModulesAsyncContractCase):
    """ТЗ 1.15ж, пакет 1.18 (B-04; арх 060 «асинхронная подготовка к выгрузке»): необязательная `prepare_unload_async(ctx)`
    зовётся задачей модуля после пометки «выгружается» и до остановки сущностей и `unload`; контекст на ней жив; не
    уложилась в дедлайн выгрузки — отменена с WARNING, выгрузка идёт дальше."""

    async def test_prepare_runs_before_unload_with_a_live_context(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'prepare_unload')
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        self.assertEqual(journal.LOADED, ['prep_ok', 'prepare:prep_ok', 'prepared:prep_ok', 'unload:prep_ok'])
        self.assertEqual(len(self.notifications(kernel, 'prep_ok.preparing', SEVERITY_INFO)), 1,
                         'контекст модуля жив на стадии подготовки')
        self.assert_no_warnings(kernel)

    async def test_hanging_prepare_is_cancelled_at_the_deadline_and_unload_still_runs(self):
        kernel = self.make_modules_kernel(modules_unload_timeout=0.2)
        self.load(kernel, 'prepare_unload_hang')
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        warnings = self.notifications(kernel, 'modules.unload_timeout', SEVERITY_WARNING)
        self.assertEqual(len(warnings), 1)
        self.assertIn('prepare_unload_async', warnings[0].payload)
        self.assertTrue(module_state('prep_hang').CANCELLED, 'зависшая подготовка отменена, а не брошена')
        self.assertEqual(journal.LOADED, ['unload:prep_hang'])
        self.assertFalse(kernel.is_alive())


class JournalEdgesTest(ModulesAsyncContractCase):
    """ТЗ 1.15ж, пакет 2.8 (M-03, M-04, M-05, M-06, M-10): журнал регистраций пишет только своё и один раз; ключи без
    регистра; жетон блокировки запуска снимается за модулем; регистрация в окне выгрузки — отказ; программная ошибка
    снятия не прячется в строку оповещения."""

    async def test_journal_edges_unload_cleanly(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'journal_edges')
        journal_kinds = [kind for kind, _key in kernel.modules._registry.get('edgy').context._journal_snapshot()]
        self.assertEqual(journal_kinds.count('acts'), 1, 'чужой акт не записан, свой — один раз')
        self.assertNotIn('tools', journal_kinds, '«Edgy_Case» и «edgy_case» — одна запись, снята')
        with as_module('edgy'):
            self.assertEqual(kernel.acts.kernel_get_act_blockers_atomic('proc.spawn'), ('edgy',))
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        self.assertEqual(self.notifications(kernel, 'modules.auto_remove_failed'), ())
        self.assertEqual(self.notifications(kernel, 'modules.journal_gap'), ())
        removed = [n.payload for n in self.notifications(kernel, 'modules.registration_auto_removed')]
        self.assertTrue(any('act_blocks' in text for text in removed), f'жетон снят за модулем: {removed}')
        self.assertTrue(module_state('edgy').REFUSED, 'регистрация в окне выгрузки отвергнута')

    async def test_programming_error_in_leftover_removal_is_not_swallowed(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'leaky')

        def broken(name):
            raise RuntimeError('ошибка ядра 1992, не владения')
        kernel.tools.kernel_delete_tool_atomic = broken
        with self.assertRaises(RuntimeError):
            await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)


class LoadingStateTest(ModulesContractCase):
    """ТЗ 1.15ж, пакет 6.21 (вердикт 5.5 а): состояние `loading` — от объявления «грузится» до «загружен» или
    «упал»; раньше запись в это время числилась «обнаруженной»."""

    def test_the_record_is_loading_while_its_load_is_announced(self):
        from kernel.modules import STATE_LOADED, STATE_LOADING
        kernel = self.make_modules_kernel()
        seen = []
        self.subscribe(kernel, MODULE_LOADING, lambda payload: seen.append(
            (payload.module, payload.state, self.info(kernel, payload.module).state)))
        self.load(kernel, 'events')
        self.assertEqual(seen, [('ev_first', STATE_LOADING, STATE_LOADING), ('ev_second', STATE_LOADING, STATE_LOADING)])
        self.assertEqual(self.info(kernel, 'ev_first').state, STATE_LOADED)


class InFlightAtUnloadTest(ModulesAsyncContractCase):
    """Запуск системы 27.10: при раннем завершении (stdin закрыт сразу) асинхронные обработчики «все модули загружены»
    у gui и files ещё шли, когда их модули выгрузились, — продолжали работу через погашенный контекст и сыпали ERROR
    `errors.reported`. Незавершённые асинхронные обработчики модуля и его фоновые задачи до `unload(ctx)` отменяются
    и дожидаются; отмена — не ошибка модуля."""

    async def test_async_handler_and_task_of_a_module_do_not_outlive_its_unload(self):
        from kernel.events import FORM_ASYNC_TASK
        from kernel.notifications import SEVERITY_ERROR
        kernel = self.make_modules_kernel()
        self.load(kernel, 'leaky')
        ctx = module_state('leaky').CTX
        gate, reached, after = asyncio.Event(), asyncio.Event(), []

        async def running(payload):
            reached.set()
            await gate.wait()
            after.append('running')
            ctx.kernel_notify_atomic(SEVERITY_INFO, 'leaky.after_gate', 'идущий обработчик после выгрузки')

        async def not_started(payload):
            after.append('not_started')
            ctx.kernel_notify_atomic(SEVERITY_INFO, 'leaky.after_gate', 'не начатый обработчик после выгрузки')

        async def task():
            await gate.wait()
            after.append('task')
            ctx.kernel_notify_atomic(SEVERITY_INFO, 'leaky.after_gate', 'задача после выгрузки')
        with as_module('leaky'):
            ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, running, FORM_ASYNC_TASK)
            ctx.kernel_subscribe_atomic(SYSTEM_SHUTTING_DOWN, not_started, FORM_ASYNC_TASK)
        ctx.kernel_spawn_task_non_atomic(task, name='gate_task')
        kernel.modules._finish_loading_atomic()                 # «все модули загружены» ещё раз: обработчик пошёл
        await asyncio.wait_for(reached.wait(), DEADLINE)
        await asyncio.wait_for(kernel.kernel_shutdown_async(0), DEADLINE)
        gate.set()
        await asyncio.sleep(0.05)
        self.assertEqual(after, [], 'ни идущий и ни не начатый обработчик, ни задача не пережили выгрузку модуля')
        errors = [n for n in self.notifications(kernel, 'errors.reported', SEVERITY_ERROR)]
        self.assertEqual(errors, [], 'отмена при выгрузке — не ошибка модуля')

    async def test_shutdown_called_from_the_module_own_task_is_not_cancelled_by_its_unload(self):
        """Остановку часто зовёт сам модуль своей задачей (bootstrap — по концу канала): выгрузка этого модуля не
        отменяет задачу, в которой она сама идёт."""
        kernel = self.make_modules_kernel()
        self.load(kernel, 'leaky')
        ctx = module_state('leaky').CTX

        async def stop():
            return await kernel.kernel_shutdown_async(0)
        handle = ctx.kernel_spawn_task_non_atomic(stop, name='stop', awaited=True)
        self.assertEqual(await handle.result_within_async(DEADLINE, world.monotonic), 0)
