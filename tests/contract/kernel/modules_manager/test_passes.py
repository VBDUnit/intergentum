# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.13 §4 п.3: проходы — зависимости раньше зависящих при любых приоритетах; при равных — приоритет по убыванию,
затем имя; цикл; цепная реакция с корневой причиной."""
from kernel.modules import STATE_FAILED, ModuleLoadError
from kernel.notifications import SEVERITY_ERROR
from tests.contract.kernel.modules_manager._support import ModulesContractCase, journal


class PassesTest(ModulesContractCase):
    def test_dependencies_first_then_priority_then_name(self):
        kernel = self.make_modules_kernel()
        report = self.load(kernel, 'deps_order')
        # Проход 1: без зависимостей — dep_a (0), dep_d (1), dep_e (1) → по приоритету по убыванию, затем имя.
        # Проход 2: dep_b (зависит от a). Проход 3: dep_c (зависит от b). Приоритеты b и c выше a — не помогают.
        self.assertEqual(journal.LOADED, ['dep_d', 'dep_e', 'dep_a', 'dep_b', 'dep_c'])
        self.assertEqual(report.loaded, tuple(journal.LOADED))
        self.assert_no_warnings(kernel)

    def test_cycle_fails_everyone_in_the_remainder(self):
        kernel = self.make_modules_kernel()
        report = self.load(kernel, 'deps_cycle')
        self.assertEqual(report.loaded, ('cyc_free',))
        self.assertEqual(sorted(report.failed), ['cyc_a', 'cyc_b'])
        cycle = self.notifications(kernel, 'modules.dependency_cycle', SEVERITY_ERROR)
        self.assertEqual(len(cycle), 1)
        self.assertIn('cyc_a', str(cycle[0].payload))
        self.assertIn('cyc_b', str(cycle[0].payload))

    def test_cycle_with_a_critical_module_is_fatal(self):
        kernel = self.make_modules_kernel()
        with self.assertRaises(ModuleLoadError):
            self.load(kernel, 'deps_cycle', {'cyc_a': {'critical': True}})

    def test_unmet_dependency_fails_with_the_root_cause(self):
        kernel = self.make_modules_kernel(strict_errors=False)  # init падает нарочно: обычный режим (080 §2)
        report = self.load(kernel, 'deps_missing')
        self.assertEqual(report.loaded, ())
        failed = self.failures(kernel)
        self.assertEqual(sorted(failed), ['chained_ghost', 'failing_init', 'needs_disabled', 'needs_failing',
                                          'needs_ghost'])
        self.assertIn('ghost', failed['needs_ghost'])
        self.assertIn('ghost', failed['chained_ghost'], 'корневая причина едет по цепочке')
        self.assertIn('failing_init', failed['needs_failing'])
        self.assertIn('disabled_dep', failed['needs_disabled'])
        self.assertEqual(self.info(kernel, 'needs_ghost').state, STATE_FAILED)
        unmet = self.notifications(kernel, 'modules.dependency_unmet', SEVERITY_ERROR)
        self.assertEqual(len(unmet), 4)

    def test_critical_dependent_of_a_missing_module_is_fatal(self):
        kernel = self.make_modules_kernel(strict_errors=False)  # init падает нарочно: обычный режим (080 §2)
        with self.assertRaises(ModuleLoadError):
            self.load(kernel, 'deps_missing', {'needs_ghost': {'critical': True}})


class AllProblemsTest(ModulesContractCase):
    """ТЗ 1.15ж, пакет 6.21 (вердикт 5.3 а): загрузка собирает ВСЕ проблемы критических модулей и отдаёт их одним
    списком — первая не обрывает проходы; некритические модули грузятся дальше (выгрузит их завершение ядра)."""

    def test_critical_failures_of_the_passes_come_in_one_list(self):
        kernel = self.make_modules_kernel(strict_errors=False)  # init падает нарочно: обычный режим (080 §2)
        with self.assertRaises(ModuleLoadError) as caught:
            self.load(kernel, 'deps_missing', {'needs_ghost': {'critical': True}, 'failing_init': {'critical': True}})
        problems = caught.exception.problems
        self.assertTrue(any('needs_ghost' in text for text in problems), problems)
        self.assertTrue(any('failing_init' in text for text in problems), problems)

    def test_a_critical_init_failure_does_not_stop_the_other_modules(self):
        from kernel.modules import STATE_LOADED
        kernel = self.make_modules_kernel(strict_errors=False)  # init падает нарочно: обычный режим (080 §2)
        with self.assertRaises(ModuleLoadError) as caught:
            self.load(kernel, 'init_raises', {'partial_then_raise': {'critical': True}})
        self.assertEqual(len(caught.exception.problems), 1)
        self.assertEqual(self.info(kernel, 'slow_init').state, STATE_LOADED, 'проходы шли дальше')

    def test_the_entry_point_unloads_the_loaded_modules_after_a_failed_load(self):
        """Точка входа на отказе загрузки гасит ядро штатно: загруженные модули выгружаются, не бросаются."""
        import asyncio
        from kernel.modules import STATE_UNLOADED
        from launch.main import _unload_after_failed_load
        kernel = self.make_modules_kernel(strict_errors=False)  # init падает нарочно: обычный режим (080 §2)
        with self.assertRaises(ModuleLoadError):
            self.load(kernel, 'init_raises', {'partial_then_raise': {'critical': True}})
        asyncio.run(_unload_after_failed_load(kernel))
        self.assertEqual(self.info(kernel, 'slow_init').state, STATE_UNLOADED)
        self.assertFalse(kernel.is_alive())

    def test_a_missing_modules_folder_is_a_load_error(self):
        """Папки модулей нет — критическая проблема загрузки по договору двери (`ModuleLoadError` с путём), а не голое
        исключение акта: точка входа ловит только его и гасит ядро штатно (находка 30.10: голый FileNotFoundError
        пролетал мимо, ядро не гасилось, сегменты разделяемой памяти оставались)."""
        import os
        kernel = self.make_modules_kernel()
        absent = os.path.join(self.tmp_dir('modules-absent-'), 'no_such_folder')
        with self.assertRaises(ModuleLoadError) as caught:
            kernel.modules.kernel_load_modules_non_atomic(absent, {})
        self.assertTrue(any(absent in text for text in caught.exception.problems), caught.exception.problems)

    def test_the_entry_point_shuts_the_kernel_down_on_any_load_failure(self):
        """Любое исключение загрузки модулей (не только `ModuleLoadError`) — точка входа гасит ядро штатно и не
        глотает исключение: процесс падает с ним, а ресурсы ядра (разделяемая память, потоки) убраны."""
        from launch.main import _load_modules
        kernel = self.make_modules_kernel()

        def broken(directory, table=None):
            raise RuntimeError('загрузчик сломан нарочно')
        kernel.modules.kernel_load_modules_non_atomic = broken
        with self.assertRaises(RuntimeError):
            _load_modules(kernel, '/modules', {})
        self.assertFalse(kernel.is_alive(), 'ядро погашено')

