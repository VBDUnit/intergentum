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
        kernel = self.make_modules_kernel()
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
        kernel = self.make_modules_kernel()
        with self.assertRaises(ModuleLoadError):
            self.load(kernel, 'deps_missing', {'needs_ghost': {'critical': True}})
