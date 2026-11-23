# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль изображений целиком на стенде (навык modules §13): загрузился — все регистрации в реестрах; выгрузился — ни
одной своей регистрации и ни одного предупреждения об автоснятии; состояния в снимке нет; тулы — рестартом.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib

from tests.stand.images._support import MODULE, ImagesStandCase


class ModuleStand(ImagesStandCase):
    async def test_registrations_and_clean_unload(self):
        state = importlib.import_module(f'modules.{MODULE}.state')
        tools, effectors, assertions = state.TOOLS, state.EFFECTORS, state.ASSERTIONS
        self.assertEqual(len(tools), 31)
        self.assertIn('image_color_diagnostics', tools)
        self.assertIn('image_render_vector', tools)
        self.assertIn('image_create_canvas', tools)
        self.assertNotIn('image_ocr', tools)
        for name in tools:
            self.assertTrue(self.kernel.tools.kernel_tool_exists_atomic(name), name)
        for name in effectors:
            self.assertTrue(self.kernel.multimodal.kernel_effector_exists_atomic(name), name)
        for name in ('get_image_png_tokens', 'get_image_svg_xml_tokens', 'get_image_bgra8_tokens',
                     'analyzer_image_is_content', 'processor_image_fit', 'processor_image_collage',
                     'encoder_image_gif', 'converter_image_color_scope'):
            self.assertIn(name, effectors)
        for name in assertions:
            self.assertTrue(self.kernel.rules.kernel_assertion_exists_atomic(name), name)
        functions = self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)
        self.assertEqual({f.name for f in functions}, {'render_image_view'})
        self.assert_no_warnings(self.kernel)

    async def test_unload_leaves_nothing(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.journal_gap'), ())

    async def test_tools_restart_after_a_snapshot(self):
        main = importlib.import_module(f'modules.{MODULE}.main')
        self.assertIsNone(main.get_i_state(None, None, ()))
