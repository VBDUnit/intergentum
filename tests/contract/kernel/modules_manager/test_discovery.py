# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.13 §4 п.1: обнаружение — папка без `main.py` не модуль; `[module]` и имя; коллизии; два `inf`; небезопасные
модули (§1 п.10); отключённые (§1 п.11); явная дверь зовётся один раз (§1 п.8)."""
from kernel.modules import (STATE_DISABLED, STATE_FAILED, STATE_LOADED, ModuleLoadError, ModulesAlreadyLoadedError)
from kernel.notifications import SEVERITY_ERROR, SEVERITY_INFO
from tests.contract.kernel.modules_manager._support import ModulesContractCase


class DiscoveryTest(ModulesContractCase):
    def test_folder_without_main_is_not_a_module(self):
        kernel = self.make_modules_kernel()
        report = self.load(kernel, 'no_main')
        self.assertEqual(report.loaded, ('plain_one',))
        self.assertEqual(report.failed, {})
        skipped = self.notifications(kernel, 'modules.folder_skipped', SEVERITY_INFO)
        self.assertEqual(len(skipped), 1)
        self.assertIn('not_a_module', str(skipped[0].payload))
        self.assert_no_warnings(kernel)

    def test_missing_section_means_folder_name(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'disabled')
        info = self.info(kernel, 'switched_on')
        self.assertEqual(info.name, 'switched_on')
        self.assertEqual(info.priority, 0, 'приоритет по умолчанию — 0 (ТЗ §1 п.2)')
        self.assertEqual(info.requires_modules, ())
        self.assertFalse(info.critical)
        self.assertFalse(info.hashed)

    def test_invalid_manifest_rejects_the_candidate(self):
        kernel = self.make_modules_kernel()
        report = self.load(kernel, 'bad_manifest')
        self.assertEqual(report.loaded, ())
        self.assertIn('bad_manifest_mod', report.failed)
        rejected = self.notifications(kernel, 'modules.candidate_rejected', SEVERITY_ERROR)
        self.assertEqual(len(rejected), 1)
        self.assertIn('priority', str(rejected[0].payload), 'ошибка валидатора называет поле')

    def test_bad_names_are_rejected_and_the_good_one_loads(self):
        kernel = self.make_modules_kernel()
        report = self.load(kernel, 'bad_name')
        self.assertEqual(report.loaded, ('good_one',))
        self.assertEqual(sorted(report.failed), ['1abc', 'My Module', '__Kernel__', 'kenrel_x', 'kernel'])
        self.assertEqual(len(self.notifications(kernel, 'modules.candidate_rejected', SEVERITY_ERROR)), 5)
        self.assertFalse(kernel.modules.kernel_module_exists_atomic('kernel'))

    def test_collision_keeps_one_by_resolution_order(self):
        kernel = self.make_modules_kernel()
        report = self.load(kernel, 'collision')
        self.assertEqual(report.loaded, ('collide',))
        self.assertTrue(self.info(kernel, 'collide').path.endswith('collide_a'), 'выше приоритет — остаётся')
        self.assertEqual(len(self.notifications(kernel, 'modules.name_collision', SEVERITY_ERROR)), 1)

    def test_collision_of_two_critical_is_fatal(self):
        kernel = self.make_modules_kernel()
        table = {'collide': {'critical': True}}
        with self.assertRaises(ModuleLoadError) as caught:
            self.load(kernel, 'collision', table)
        self.assertIn('collide', str(caught.exception))

    def test_two_infinite_priorities_fail_before_the_first_pass(self):
        kernel = self.make_modules_kernel()
        report = self.load(kernel, 'two_inf')
        self.assertEqual(report.loaded, ())
        self.assertEqual(sorted(report.failed), ['inf_a', 'inf_b'])
        self.assertEqual(len(self.notifications(kernel, 'modules.candidate_rejected', SEVERITY_ERROR)), 2)

    def test_unsafe_module_is_refused_unless_allowed(self):
        kernel = self.make_modules_kernel()
        report = self.load(kernel, 'unsafe')
        self.assertEqual(report.loaded, ('safe_neighbor',))
        self.assertIn('unsafe_echo', report.failed)
        self.assertEqual(len(self.notifications(kernel, 'modules.unsafe_refused', SEVERITY_ERROR)), 1)
        self.assertFalse(self.info(kernel, 'safe_neighbor').unsafe)

    def test_unsafe_module_loads_when_allowed(self):
        kernel = self.make_modules_kernel(modules_allow_unsafe=True)
        report = self.load(kernel, 'unsafe')
        self.assertEqual(report.loaded, ('safe_neighbor', 'unsafe_echo'))
        self.assertTrue(self.info(kernel, 'unsafe_echo').unsafe)
        self.assert_no_warnings(kernel)

    def test_unsafe_critical_without_permission_is_fatal(self):
        kernel = self.make_modules_kernel()
        with self.assertRaises(ModuleLoadError):
            self.load(kernel, 'unsafe', {'unsafe_echo': {'critical': True}})

    def test_disabled_module_is_not_loaded(self):
        kernel = self.make_modules_kernel()
        report = self.load(kernel, 'disabled')
        self.assertEqual(report.loaded, ('switched_on',))
        self.assertEqual(self.info(kernel, 'switched_off').state, STATE_DISABLED)
        self.assertFalse(kernel.modules.kernel_module_exists_atomic('switched_off'))
        self.assertEqual(kernel.modules.kernel_get_module_names_atomic(), ('switched_on',))
        self.assert_no_warnings(kernel)

    def test_disabled_critical_is_fatal(self):
        kernel = self.make_modules_kernel()
        with self.assertRaises(ModuleLoadError):
            self.load(kernel, 'disabled', {'switched_off': {'critical': True}})

    def test_missing_critical_is_fatal(self):
        kernel = self.make_modules_kernel()
        with self.assertRaises(ModuleLoadError) as caught:
            self.load(kernel, 'disabled', {'ghost': {'critical': True}})
        self.assertIn('ghost', str(caught.exception))

    def test_load_door_is_called_once(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'disabled')
        with self.assertRaises(ModulesAlreadyLoadedError):
            self.load(kernel, 'disabled')

    def test_kernel_alone_has_no_modules(self):
        kernel = self.make_modules_kernel()
        self.assertEqual(kernel.modules.kernel_get_module_names_atomic(), ())
        self.assertEqual(kernel.modules.kernel_get_modules_atomic(), ())

    def test_infos_cover_every_discovered_candidate(self):
        kernel = self.make_modules_kernel()
        self.load(kernel, 'bad_name')
        states = {m.name: m.state for m in kernel.modules.kernel_get_modules_atomic()}
        self.assertEqual(states['good_one'], STATE_LOADED)
        self.assertEqual(states['kernel'], STATE_FAILED)
        self.assertTrue(self.info(kernel, 'kernel').failure)
