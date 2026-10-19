# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.16 §3 п.1–2, границы менеджера модулей (080 §2 п.1, п.4; вердикт 1 открытия): `init`, `unload`, функции
состояния, публичные функции с перехватом и без, фоновые задачи модуля; политики по критичности из табеля."""
import asyncio

from kernel.errors import EXIT_CODE_ERROR_POLICY, ErrorAction, ErrorKind
from kernel.modules import STATE_FAILED, ModuleLoadError
from tests._support.waiting import wait_until_async
from tests.contract.kernel.errors_and_guards._support import (ErrorsAsyncContractCase, ErrorsContractCase, as_module,
                                                              module_state)
from tests.contract.sync._support import DEADLINE


class InitTest(ErrorsContractCase):
    def test_noncritical_init_failure_normal_mode_module_failed_and_loading_goes_on(self):
        kernel = self.make_errors_kernel(strict=False)
        report = self.load(kernel, 'init_fails')
        self.assertEqual(report.loaded, ())
        self.assertEqual(kernel.modules.kernel_get_module_info_atomic('faulty_init').state, STATE_FAILED)
        error = self.one_report(ErrorKind.MODULE_INIT_ERROR)
        self.assertEqual((error.culprit, error.critical, error.action), ('faulty_init', False, ErrorAction.LOG))
        self.assertEqual(self.notifications(kernel, 'modules.init_failed'), (), 'заглушка захода 13 снята')

    def test_strict_mode_rethrows_to_the_loader(self):
        kernel = self.make_errors_kernel(strict=True)
        with self.assertRaises(RuntimeError):
            self.load(kernel, 'init_fails')
        self.assertEqual(self.one_report(ErrorKind.MODULE_INIT_ERROR).culprit, 'faulty_init')

    def test_critical_init_failure_still_fails_the_load(self):
        kernel = self.make_errors_kernel(strict=False)
        with self.assertRaises(ModuleLoadError):
            self.load(kernel, 'init_fails', {'faulty_init': {'critical': True}})
        error = self.one_report(ErrorKind.MODULE_INIT_ERROR)
        self.assertTrue(error.critical)
        self.assertEqual(error.action, ErrorAction.SHUTDOWN)


class PublicFunctionTest(ErrorsContractCase):
    def loaded(self, strict=True, table=None):
        kernel = self.make_errors_kernel(strict=strict)
        self.load(kernel, 'boundaries', table)
        return kernel

    def test_without_the_flag_nothing_is_caught_and_nothing_is_reported(self):
        kernel = self.loaded()
        with as_module('caller'), self.assertRaises(LookupError):
            kernel.modules.kernel_call_module_function_atomic('faulty', 'boom_free')
        self.assertEqual(self.reports, [], 'межмодульный вызов без перехвата — питон как есть (080 §2 п.4)')

    def test_with_the_flag_the_caller_still_gets_the_error_and_it_is_reported(self):
        for strict in (False, True):
            with self.subTest(strict=strict):
                kernel = self.loaded(strict)
                with as_module('caller'), self.assertRaises(LookupError) as caught:
                    kernel.modules.kernel_call_module_function_atomic('faulty', 'boom_caught')
                report = self.one_report(ErrorKind.PUBLIC_FUNCTION_ERROR)
                self.assertEqual(report.culprit, 'faulty', 'виновник — владелец функции, не вызывающий')
                self.assertIn('boom_caught', report.where)
                self.assertTrue(any('public_function_error' in note for note in caught.exception.__notes__))
                kernel.shutdown()

    def test_flag_is_part_of_the_function_info(self):
        kernel = self.loaded()
        infos = {info.name: info for info in kernel.modules.kernel_get_module_public_functions_atomic('faulty')}
        self.assertTrue(infos['boom_caught'].catch_errors)
        self.assertFalse(infos['boom_free'].catch_errors, 'по умолчанию — не ловить (вердикт 1)')

    def test_state_function_failure_is_module_state_error(self):
        kernel = self.loaded(strict=False)
        module_state('faulty').STATE_RAISES = True
        self.addCleanup(setattr, module_state('faulty'), 'STATE_RAISES', False)
        outcome = kernel.modules.call_state('faulty', 'get_i_state', None, lambda: ())
        self.assertIsNotNone(outcome[2], 'функция состояния «не ответила»')
        self.assertEqual(self.one_report(ErrorKind.MODULE_STATE_ERROR).culprit, 'faulty')


class PolicyByCriticalityTest(ErrorsAsyncContractCase):
    async def test_critical_module_call_error_is_one_call_not_the_system(self):
        """Вердикт 19.10 (отчёт 2.6 ч. II): сбой одного вызова публичной функции критического модуля — ошибка вызова,
        не останов; останов по критичности — из файла политик либо у структурных классов (`init`, состояние)."""
        kernel = self.make_errors_kernel(strict=False)
        self.load(kernel, 'boundaries', {'faulty': {'critical': True}})
        with as_module('caller'), self.assertRaises(LookupError):
            kernel.modules.kernel_call_module_function_atomic('faulty', 'boom_caught')
        report = self.one_report(ErrorKind.PUBLIC_FUNCTION_ERROR)
        self.assertEqual((report.critical, report.action), (True, ErrorAction.LOG))
        await asyncio.sleep(0)
        self.assertTrue(kernel.is_alive())

    async def test_critical_module_error_stops_the_system_with_code_92_when_the_file_says_so(self):
        kernel = self.make_errors_kernel(strict=False, error_policies={'kinds': {'public_function_error': {'critical': 'shutdown'}}})
        self.load(kernel, 'boundaries', {'faulty': {'critical': True}})
        with as_module('caller'), self.assertRaises(LookupError):
            kernel.modules.kernel_call_module_function_atomic('faulty', 'boom_caught')
        report = self.one_report(ErrorKind.PUBLIC_FUNCTION_ERROR)
        self.assertEqual((report.critical, report.action), (True, ErrorAction.SHUTDOWN))
        self.assertTrue(await wait_until_async(lambda: kernel.shutdown_completed.is_set(), DEADLINE))
        self.assertEqual(kernel.exit_code, EXIT_CODE_ERROR_POLICY)

    async def test_noncritical_module_error_logs_and_lives(self):
        kernel = self.make_errors_kernel(strict=False)
        self.load(kernel, 'boundaries')
        with as_module('caller'), self.assertRaises(LookupError):
            kernel.modules.kernel_call_module_function_atomic('faulty', 'boom_caught')
        await asyncio.sleep(0)
        self.assertTrue(kernel.is_alive())
        self.assertFalse(kernel.is_shutting_down())


class UnloadAndTasksTest(ErrorsAsyncContractCase):
    async def test_unload_failure_is_module_unload_error_and_shutdown_goes_on(self):
        kernel = self.make_errors_kernel(strict=False)
        self.load(kernel, 'boundaries')
        module_state('faulty').UNLOAD_RAISES = True
        self.addCleanup(setattr, module_state('faulty'), 'UNLOAD_RAISES', False)
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        self.assertEqual(self.one_report(ErrorKind.MODULE_UNLOAD_ERROR).culprit, 'faulty')
        self.assertTrue(kernel.shutdown_completed.is_set())

    async def test_module_task_failure_is_background_task_error_of_the_module(self):
        kernel = self.make_errors_kernel(strict=True)
        self.load(kernel, 'boundaries')

        async def falls():
            raise OverflowError('фоновая задача модуля переполнилась')
        module_state('faulty').CTX.kernel_spawn_task_non_atomic(falls, name='overflow')
        self.assertTrue(await wait_until_async(lambda: self.reports_of(ErrorKind.BACKGROUND_TASK_ERROR), DEADLINE))
        report = self.one_report(ErrorKind.BACKGROUND_TASK_ERROR)
        self.assertEqual(report.culprit, 'faulty')
        self.assertIn('overflow', report.where)
        self.assertEqual(self.notifications(kernel, 'modules.task_failed'), ())

    async def test_kernel_task_failure_is_internal_kernel_error(self):
        """Задача ядра без своего разбора — `internal_kernel_error`, виновник `kernel` (критический всегда); политика
        здесь — `log`, чтобы тест видел доклад, а не остановку."""
        kernel = self.make_errors_kernel(strict=True, error_policies={'kinds': {
            'internal_kernel_error': {'critical': 'log'}}})
        from kernel.tasks import spawn_kernel_task

        async def falls():
            raise MemoryError('задача ядра упала')
        spawn_kernel_task(falls, name='kernel.test_falls', loop=kernel.event_loop, kernel=kernel)
        self.assertTrue(await wait_until_async(lambda: self.reports_of(ErrorKind.INTERNAL_KERNEL_ERROR), DEADLINE))
        report = self.one_report(ErrorKind.INTERNAL_KERNEL_ERROR)
        self.assertEqual((report.culprit, report.critical), ('kernel', True))
        self.assertIn('kernel.test_falls', report.where)
        self.assertEqual(self.notifications(kernel, 'kernel.task_failed'), ())
