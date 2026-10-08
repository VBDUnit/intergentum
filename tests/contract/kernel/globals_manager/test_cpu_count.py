# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Число логических ядер (вердикт архитектора при заходе 1.11в, по образцу языка системы, арх 040 §5.4): ядро
узнаёт его один раз явным шагом сборки после старта менеджера актов (акт `sys.cpu_count`) и держит неизменяемым
свойством `Kernel.cpu_count`; намеренный дубль — глобальная переменная ядра `kernel_local_cpu_count`, её пишет менеджер
глобальных при своём старте в корневом процессе. Модули не пишут переменные с префиксом `kernel_`."""
from kernel.acts import names
from kernel.globals.errors import GlobalVariableAccessError
from tests.contract.kernel.globals_manager._support import GlobalsContractCase, act, as_module


class CpuCountTest(GlobalsContractCase):
    def test_kernel_property_matches_the_act_and_is_read_only(self):
        kernel = self.make_globals_kernel()
        expected = kernel.acts.kernel_get_act_atomic(names.CPU_COUNT_ACT_NAME).run().value
        self.assertEqual(kernel.cpu_count, expected)
        self.assertGreaterEqual(kernel.cpu_count, 1)
        with self.assertRaises(AttributeError):
            kernel.cpu_count = 64

    def test_kernel_global_duplicates_the_property(self):
        kernel = self.make_globals_kernel()
        self.assertEqual(act(kernel, 'global.var.get', 'kernel_local_cpu_count'), kernel.cpu_count)
        self.assertEqual(kernel.globals.kernel_global_get_atomic('kernel_local_cpu_count'), kernel.cpu_count)

    def test_ordinary_write_to_the_kernel_variable_is_refused(self):
        kernel = self.make_globals_kernel()
        with as_module('stranger'):
            with self.assertRaises(GlobalVariableAccessError):
                act(kernel, 'global.var.set', 'kernel_local_cpu_count', 1024)
        self.assertEqual(act(kernel, 'global.var.get', 'kernel_local_cpu_count'), kernel.cpu_count)
