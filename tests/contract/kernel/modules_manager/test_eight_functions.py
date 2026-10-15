# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.13 §4 п.4: восемь функций — нет любой или корутина → ошибка до `init`; исключение в `init` по критичности
(§1 п.14) с откатом частичных регистраций по журналу; `ctx` — один объект; медленный `init` — диагностика."""
from kernel.modules import STATE_FAILED, ModuleContextDeadError, ModuleLoadError
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
import asyncio

from tests.contract.kernel.modules_manager._support import (ModulesAsyncContractCase, ModulesContractCase, as_module,
                                                            journal, module_state)
from tests.contract.sync._support import DEADLINE


class EightFunctionsTest(ModulesContractCase):
    def test_missing_or_async_protocol_function_fails_before_init(self):
        kernel = self.make_modules_kernel()
        report = self.load(kernel, 'missing_function')
        self.assertEqual(report.loaded, ())
        failed = self.failures(kernel)
        self.assertIn('restore_tool_state', failed['seven_funcs'])
        self.assertIn('init', failed['async_init'])
        self.assertIn('get_i_state', failed['old_arity'], 'функция состояния без описания захвата — не по протоколу')
        self.assertIn('арност', failed['old_arity'])
        self.assertEqual(len(self.notifications(kernel, 'modules.candidate_rejected', SEVERITY_ERROR)), 3)

    def test_optional_prepare_unload_must_be_async_with_one_argument(self):
        """Необязательная стадия подготовки к выгрузке (арх 060): есть — обязана быть `async def` с одним аргументом;
        иначе модуль не грузится с понятной причиной (ТЗ 1.15ж, пакет 1.18)."""
        kernel = self.make_modules_kernel()
        report = self.load(kernel, 'prepare_unload_bad')
        self.assertEqual(report.loaded, ())
        failed = self.failures(kernel)
        self.assertIn('prepare_unload_async', failed['prep_sync'])
        self.assertIn('async def', failed['prep_sync'])
        self.assertIn('prepare_unload_async', failed['prep_arity'])
        self.assertIn('арност', failed['prep_arity'])

    def test_noncritical_init_failure_rolls_back_registrations(self):
        kernel = self.make_modules_kernel(strict_errors=False)
        report = self.load(kernel, 'init_raises')
        self.assertEqual(report.loaded, ('slow_init',))
        self.assertEqual(self.info(kernel, 'partial_then_raise').state, STATE_FAILED)
        self.assertEqual(journal.LOADED, ['partial_then_raise:registered'], 'регистрация до падения состоялась')
        with as_module('nobody'):
            self.assertFalse(kernel.tools.kernel_tool_exists_atomic('partial_noop'), 'частичная регистрация снята')
        failed = [n for n in self.notifications(kernel, 'errors.reported', SEVERITY_ERROR)
                  if n.payload['kind'] == 'module_init_error']
        self.assertEqual(len(failed), 1, 'init — доклад воронки 080 (заход 1.16), init обычного режима не перебрасывается')
        self.assertIn('init упал после регистрации', failed[0].payload['error_text'])
        self.assertIn('Traceback', failed[0].payload['trace'], 'трасса — в оповещении')
        self.assertTrue(self.notifications(kernel, 'modules.registration_auto_removed', SEVERITY_WARNING))

    def test_critical_init_failure_is_fatal(self):
        kernel = self.make_modules_kernel(strict_errors=False)
        with self.assertRaises(ModuleLoadError) as caught:
            self.load(kernel, 'init_raises', {'partial_then_raise': {'critical': True}})
        self.assertIn('partial_then_raise', str(caught.exception))

    def test_slow_init_is_reported_when_the_threshold_is_set(self):
        kernel = self.make_modules_kernel(modules_init_warning=0.01, strict_errors=False)
        self.load(kernel, 'init_raises')
        slow = self.notifications(kernel, 'modules.slow_init', SEVERITY_WARNING)
        self.assertEqual([n for n in slow if 'slow_init' in str(n.payload)] != [], True, slow)

    def test_slow_init_is_silent_by_default(self):
        kernel = self.make_modules_kernel(strict_errors=False)
        self.load(kernel, 'init_raises')
        self.assertEqual(self.notifications(kernel, 'modules.slow_init'), ())


class ContextIdentityTest(ModulesAsyncContractCase):
    async def test_same_context_object_in_init_and_after_unload(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'leaky')
        state = module_state('leaky')
        ctx = state.CTX
        self.assertIsNotNone(ctx)
        self.assertEqual(ctx.module_name, 'leaky')
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        self.assertIs(state.UNLOAD_CTX, ctx, 'unload получает тот же экземпляр')
        with self.assertRaises(ModuleContextDeadError):
            ctx.kernel_get_module_names_atomic()
