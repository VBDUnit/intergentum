# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд распознавателя, часть «модуль» (ТЗ 2.3 §2.2, §2.3, §2.20): загрузка критическим и тихим, настройки по схеме
(таблица локализаторов и маркеры рассуждений из поставки), подписки с наивысшим приоритетом, выгрузка без автоснятий."""
from kernel.activities import MESSAGE_ADDED_EVENTS
from kernel.events import FORM_SYNC
from kernel.modules import STATE_LOADED
from tests.stand.recognizer._support import MODULE, RecognizerStandCase

META_CHANGED = 'after_kernel_change_message_meta_atomic'
#: Приоритет обработчика (ТЗ §2.3): первым из синхронных — заглушить секрет напечатанного вызова раньше всех.
PRIORITY = 1992


class ModuleLifecycleTest(RecognizerStandCase):
    async def test_loaded_critical_and_silent(self):
        info = self.kernel.modules.kernel_get_module_info_atomic(MODULE)
        self.assertEqual((info.state, info.critical), (STATE_LOADED, True))
        self.assert_no_warnings(self.kernel)

    async def test_settings_from_the_shipped_file(self):
        settings = self.code('state').SETTINGS
        opens = [row.open for row in settings.detector.localizers]
        for marker in ('<tool_call>', '<minimax:tool_call>', '[TOOL_CALLS]', '<|python_tag|>', '<|tool_call_begin|>',
                       '<｜tool▁call▁begin｜>', 'to=functions.', '<|tool_call>', '```tool_call'):
            self.assertIn(marker, opens)
        self.assertEqual(settings.detector.max_message_size, 199205)
        self.assertIn(['<think>', '</think>'], settings.zones.thinking)

    async def test_subscriptions_first_of_all(self):
        for event in MESSAGE_ADDED_EVENTS + (META_CHANGED,):
            with self.subTest(event):
                self.assertEqual(self.mine(event), [(FORM_SYNC, PRIORITY)])

    async def test_unload_leaves_no_registrations_behind(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.journal_gap'), ())
