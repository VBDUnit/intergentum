# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей, часть «модуль» (ТЗ 2.5 §2.2, §2.12): загрузка критическим и тихим, настройки по схеме с
умолчаниями из поставки, функции снимка без кухни, выгрузка без автоснятий."""
from kernel.modules import STATE_LOADED
from tests.stand.roles._support import MODULE, RolesStandCase


class ModuleLifecycleTest(RolesStandCase):
    async def test_loaded_critical_and_silent(self):
        info = self.kernel.modules.kernel_get_module_info_atomic(MODULE)
        self.assertEqual((info.state, info.critical), (STATE_LOADED, True))
        self.assert_no_warnings(self.kernel)

    async def test_settings_defaults_from_the_shipped_file(self):
        settings = self.code('state').SETTINGS
        self.assertIs(settings.scan.include_working_dir, False, 'роли рабочей папки по умолчанию не ищутся')
        self.assertEqual(settings.search.max_results, 20)
        self.assertEqual(settings.grouping.token_budget, 9050)
        self.assertIs(settings.taboo.auto_external, False)
        self.assertIs(settings.taboo.deny_lethal_triad, False)
        self.assertEqual(settings.descriptions.inference_language, 'en')
        self.assertEqual(settings.render.missing_policy, 'keep')

    async def test_state_functions_have_no_kitchen(self):
        main = self.code('main')
        self.assertIsNone(main.get_i_state(None, None, lambda: ()))
        self.assertIsNone(main.get_p_state(None, None, lambda: (), None, ()))

    async def test_unload_leaves_no_registrations_behind(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.journal_gap'), ())
