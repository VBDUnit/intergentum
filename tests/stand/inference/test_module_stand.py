# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля инференса, часть «модуль» (ТЗ 2.2 §2.2, §4, вердикт Н2): загрузка тихо и критическим, стоковая
поставка (список подключений пуст, доступны типы подключений), акты генерации и `finish_task`
зарегистрированы, выгрузка без автоснятий."""
import tomllib

from kernel.modules import STATE_LOADED
from tests.stand.inference._support import MODULE, InferenceStandCase, as_module, stock_settings

ACTS = ('inference.generation.begin', 'inference.generation.next', 'inference.generation.finish',
        'inference.models.list')


class StockSettingsTest(InferenceStandCase):
    async def test_clean_profile_has_no_connections_until_operator_adds_one(self):
        stock = tomllib.loads(stock_settings())
        self.assertEqual(stock['default_provider'], '')
        self.assertEqual(stock['providers'], {})
        settings = await self.kernel.modules.kernel_read_settings_async(MODULE)
        markup = settings.node('providers').markup
        template = markup['template']
        presets = markup['presets']
        for name, preset in presets.items():
            with self.subTest(preset=name):
                self.assertTrue(set(preset['primary']) <= template.keys())
                for field, value in preset['values'].items():
                    self.assertIn(field, template)
                    self.assertNotEqual(template[field].get('type'), 'secret')
                    if 'values' in template[field]:
                        self.assertIn(value, template[field]['values'])
        self.assertEqual(presets['lmstudio']['values']['base_url'], 'http://localhost:1234/v1')
        self.assertEqual(presets['openrouter']['values']['placement'], 'cloud')


class ModuleLifecycleTest(InferenceStandCase):
    async def test_loaded_critical_and_silent(self):
        info = self.kernel.modules.kernel_get_module_info_atomic(MODULE)
        self.assertEqual((info.state, info.critical), (STATE_LOADED, True))
        self.assert_no_warnings(self.kernel)

    async def test_acts_and_finish_task_are_registered(self):
        with as_module(MODULE):
            for name in ACTS:
                self.assertIsNotNone(self.kernel.acts.kernel_get_act_atomic(name), name)
            tool = self.kernel.tools.kernel_get_tool_info_atomic('finish_task')
        self.assertEqual(tool.owner, MODULE)
        self.assertTrue(tool.describe('ru').strip() and tool.describe('en').strip())

    async def test_unload_leaves_no_registrations_behind(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.journal_gap'), ())
