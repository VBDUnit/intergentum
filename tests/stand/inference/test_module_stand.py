# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля инференса, часть «модуль» (ТЗ 2.2 §2.2, §4, вердикт Н2): загрузка тихо и критическим, стоковая
поставка («LM Studio или ничего»: дамми в поставке нет, OpenRouter выключен), акты генерации и `finish_task`
зарегистрированы, выгрузка без автоснятий."""
import tomllib

from kernel.modules import STATE_LOADED
from tests.stand.inference._support import MODULE, InferenceStandCase, as_module, stock_settings

ACTS = ('inference.generation.begin', 'inference.generation.next', 'inference.generation.finish',
        'inference.models.list')


class StockSettingsTest(InferenceStandCase):
    async def test_stock_default_is_lm_studio_and_there_is_no_dummy(self):
        stock = tomllib.loads(stock_settings())
        self.assertEqual(stock['default_provider'], 'lmstudio')
        self.assertNotIn('dummy', stock['providers'], 'дамми по умолчанию — никогда (вердикт Н2)')
        lmstudio = stock['providers']['lmstudio']
        self.assertEqual((lmstudio['family'], lmstudio['dialect'], lmstudio['base_url']),
                         ('OPENAI_CHAT', 'lmstudio', 'http://localhost:1234/v1'))
        openrouter = stock['providers']['openrouter']
        self.assertEqual((openrouter['base_url'], openrouter['enabled'], openrouter['token']),
                         ('https://openrouter.ai/api/v1', False, ''))
        strata = stock['providers']['strata']
        self.assertEqual((strata['family'], strata['dialect'], strata['placement'], strata['base_url'],
                          strata['enabled'], strata['token']),
                         ('OPENAI_CHAT', 'llamacpp', 'local', 'http://127.0.0.1:8080/v1', False, ''),
                         'Strata на этой машине — в поставке выключенной (решение владельца 06.11)')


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
