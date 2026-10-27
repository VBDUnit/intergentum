# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд менеджера модулей (ТЗ 1.13 §4 п.12): дамми-модуль грузится и выгружается чисто на живом ядре — ноль
предупреждений, реестры пусты, контекст погашен; папка наборов фикстур рядом — не модуль."""
import asyncio

from kernel.modules import STATE_LOADED, STATE_UNLOADED
from tests._support.module_packages import load_modules
from tests.contract.kernel.modules_manager._support import DUMMIES_DIR, ModulesAsyncContractCase
from tests.contract.sync._support import DEADLINE


class DummyStandTest(ModulesAsyncContractCase):
    async def test_dummy_loads_and_unloads_cleanly(self):
        kernel = self.make_modules_kernel()
        report = load_modules(kernel, DUMMIES_DIR, {})
        self.assertEqual(report.loaded, ('dummy',))
        self.assertEqual(report.failed, {})
        info = kernel.modules.kernel_get_module_info_atomic('dummy')
        self.assertEqual((info.state, info.priority, info.critical), (STATE_LOADED, -1000, False))
        self.assert_no_warnings(kernel)
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        self.assertEqual(kernel.modules.kernel_get_module_info_atomic('dummy').state, STATE_UNLOADED)
        self.assert_no_warnings(kernel)

    async def test_dummy_is_critical_when_the_table_says_so(self):
        kernel = self.make_modules_kernel()
        load_modules(kernel, DUMMIES_DIR, {'dummy': {'critical': True}})
        self.assertTrue(kernel.modules.kernel_get_module_info_atomic('dummy').critical)
        await asyncio.wait_for(kernel.kernel_shutdown_async(), DEADLINE)
        self.assert_no_warnings(kernel)
