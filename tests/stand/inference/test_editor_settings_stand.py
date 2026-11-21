# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Действующий режим редактора читается через публичную функцию модуля."""
from tests._support.frames import as_module
from tests._support.settings import write_settings_async
from tests.stand.inference._support import InferenceStandCase


class EditorSettingsTest(InferenceStandCase):
    def rich(self):
        with as_module('tester'):
            return self.kernel.modules.kernel_call_module_function_atomic('inference', 'inference_message_editor_rich')

    async def test_default_and_hot_override(self):
        self.assertIs(self.rich(), True)
        await write_settings_async(self.kernel, 'inference', {('use_wysiwyg',): False})
        self.assertTrue(await self.wait_for(lambda: self.rich() is False))
        await write_settings_async(self.kernel, 'inference', {('use_wysiwyg',): True})
        self.assertTrue(await self.wait_for(lambda: self.rich() is True))
