# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Настройки инференса, которые применяются без перезапуска."""
from kernel.modules.errors import SettingsValueError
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

    async def test_switch_default_to_loaded_provider(self):
        def active_default():
            return self.kernel.globals.kernel_global_try_get_atomic('default_inference_provider')

        self.assertEqual(active_default(), (True, 'dummy'))
        for name in ('', 'lmstudio', 'dummy'):
            await write_settings_async(self.kernel, 'inference', {('default_provider',): name})
            self.assertTrue(await self.wait_for(lambda: active_default() == (True, name)), name)

    async def test_select_unavailable_provider_keeps_the_operator_choice(self):
        await write_settings_async(self.kernel, 'inference', {('default_provider',): 'openrouter'})
        self.assertTrue(await self.wait_for(lambda: self.kernel.globals.kernel_global_try_get_atomic(
            'default_inference_provider') == (True, 'openrouter')))

    async def test_saving_provider_options_preserves_the_default_set(self):
        manager = self.kernel.modules
        settings = await manager.kernel_read_settings_async('inference')
        providers = settings.get('providers')
        original = providers['lmstudio']['models']
        providers['lmstudio']['max_parallel'] = 2
        settings.set('providers', providers)
        await manager.kernel_write_settings_async(settings)
        saved = (await manager.kernel_read_settings_async('inference')).get('providers')
        self.assertEqual(saved.keys(), providers.keys())
        self.assertEqual(saved['lmstudio']['models'], original)
        self.assertEqual(saved['lmstudio']['max_parallel'], 2)

    async def test_case_collision_is_refused_before_saving(self):
        settings = await self.kernel.modules.kernel_read_settings_async('inference')
        providers = settings.get('providers')
        providers['LMSTUDIO'] = dict(providers['lmstudio'])
        with self.assertRaisesRegex(SettingsValueError, 'lmstudio.*LMSTUDIO'):
            settings.set('providers', providers)
