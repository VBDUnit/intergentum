# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Арх 060 «Фоновые задачи»; ТЗ 1.15ж, пакет 1.13 (N-01): задача модуля рождается только дверью контекста
`kernel_spawn_task_non_atomic(fn, *args, name=…, awaited=False)` — кадр «задача» с идентичностью модуля, отсоединённый
контекст (из синхронного обработчика под замком задача всё равно зовёт акты), доклад `background_task_error` при падении
(при `awaited` — тишина, исход у ожидающего), задача до сигнала «цикл запущен» ждёт его."""
import asyncio

from kernel.action_context import current_identity, current_module
from kernel.atomic import in_atomic_operation, in_sync_handler
from kernel.modules import ModuleContextDeadError
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO
from tests.contract.kernel.modules_manager._support import ModulesAsyncContractCase, ModulesContractCase, module_state
from tests.contract.sync._support import DEADLINE


class ModuleTasksTest(ModulesAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_modules_kernel()
        self.load(self.kernel, 'leaky')
        self.ctx = module_state('leaky').CTX

    async def test_task_acts_as_the_module_and_returns_its_result(self):
        seen = []

        async def work(value):
            seen.append((current_module(), str(current_identity())))
            self.ctx.kernel_notify_atomic(SEVERITY_INFO, 'leaky.task_ran', f'{value}')
            return value * 2
        handle = self.ctx.kernel_spawn_task_non_atomic(work, 996, name='doubler')
        self.assertEqual(await asyncio.wait_for(handle.result_async(self.kernel.is_alive), DEADLINE), 1992)
        self.assertEqual(seen[0][0], 'leaky', 'кадр задачи несёт идентичность модуля')
        self.assertEqual(len(self.notifications(self.kernel, 'leaky.task_ran', SEVERITY_INFO)), 1)
        self.assertEqual(handle.name, 'leaky:doubler')

    async def test_task_spawned_from_a_sync_handler_under_the_lock_is_detached_from_its_flags(self):
        flags, done = [], asyncio.Event()

        async def probe():
            flags.append((in_atomic_operation(), in_sync_handler()))
            exists = self.kernel.acts.kernel_get_act_atomic('fs.file.exists')   # не атомарный акт — под флагами гейт отказал бы
            flags.append(exists.run(self.tmp_dir()).value)
            done.set()

        def handler(payload):
            flags.append((in_atomic_operation(), in_sync_handler()))
            self.ctx.kernel_spawn_task_non_atomic(probe, name='probe')
        self.subscribe(self.kernel, 'all_modules_loaded_atomic', handler)
        self.kernel.modules._finish_loading_atomic()
        await asyncio.wait_for(done.wait(), DEADLINE)
        self.assertEqual(flags, [(True, True), (False, False), True], 'постановщик под флагами, задача — нет')
        self.assert_no_warnings(self.kernel)

    async def test_failure_is_reported_as_the_module_task_unless_awaited(self):
        async def boom():
            raise RuntimeError('упало (0905)')
        handle = self.ctx.kernel_spawn_task_non_atomic(boom, name='boom')
        with self.assertRaises(RuntimeError):
            await asyncio.wait_for(handle.result_async(self.kernel.is_alive), DEADLINE)
        errors = self._task_reports()
        self.assertEqual(len(errors), 1)
        self.assertIn('«boom»', errors[0].payload['where'])
        self.assertEqual(errors[0].payload['culprit'], 'leaky')
        self.assertEqual(len(self.notifications(self.kernel, 'errors.reported')), 1, 'доклад один — модульный')
        awaited = self.ctx.kernel_spawn_task_non_atomic(boom, name='boom_awaited', awaited=True)
        with self.assertRaises(RuntimeError):
            await asyncio.wait_for(awaited.result_async(self.kernel.is_alive), DEADLINE)
        self.assertEqual(len(self._task_reports()), 1, 'ожидаемая задача не докладывает: исход у ожидающего')

    def _task_reports(self):
        """Доклады воронки о задачах модуля (`background_task_error`; заход 1.16 — вместо `modules.task_failed`)."""
        return [n for n in self.notifications(self.kernel, 'errors.reported', SEVERITY_ERROR)
                if n.payload['kind'] == 'background_task_error']

    async def test_bad_arguments_and_dead_context_are_refused(self):
        with self.assertRaises(TypeError):
            self.ctx.kernel_spawn_task_non_atomic('не вызываемое', name='x')

        async def work():
            return None
        with self.assertRaises(TypeError):
            self.ctx.kernel_spawn_task_non_atomic(work, name='')
        await asyncio.wait_for(self.kernel.kernel_shutdown_async(), DEADLINE)
        with self.assertRaises(ModuleContextDeadError):
            self.ctx.kernel_spawn_task_non_atomic(work, name='late')


class ModuleTasksBeforeLoopTest(ModulesContractCase):
    def test_task_before_the_loop_signal_is_deferred_until_it(self):
        kernel = self.make_modules_kernel(attach=False)
        self.load(kernel, 'leaky')
        ctx = module_state('leaky').CTX
        seen = []

        async def work():
            seen.append(current_module())
        handle = ctx.kernel_spawn_task_non_atomic(work, name='early')
        self.assertFalse(handle.is_done())

        async def run():
            kernel.kernel_attach_event_loop_non_atomic()
            await handle.result_async(kernel.is_alive)
        asyncio.run(run())
        self.assertEqual(seen, ['leaky'], 'задача до сигнала «цикл запущен» ждёт его, не теряется')
        self.assertEqual(self.notifications(kernel, 'kernel.loop_auto_attached'), ())
