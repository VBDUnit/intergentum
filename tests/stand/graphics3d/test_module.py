# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль трёхмерной графики целиком на стенде (навык modules §13): загрузился — все регистрации в реестрах;
выгрузился — ни одной своей регистрации и ни одного предупреждения об автоснятии; состояния в снимке нет; дверь хоста
либы в процессе системы — дверь шрифтов.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib

from tests.stand.graphics3d._support import MODULE, Graphics3dStandCase


class ModuleStand(Graphics3dStandCase):
    async def test_registrations(self):
        state = importlib.import_module(f'modules.{MODULE}.state')
        for name in state.EFFECTORS:
            self.assertTrue(self.kernel.multimodal.kernel_effector_exists_atomic(name), name)
        for name in ('analyzer_model_is_content', 'get_model_x_m3d_tokens', 'get_model_gltf_binary_tokens',
                     'get_application_x_3ds_tokens', 'get_image_vnd_dxf_tokens', 'get_image_x_exr_tokens',
                     'decoder_model_gltf_binary', 'decoder_model_x_3ds', 'encoder_model_stl', 'encoder_model_obj',
                     'decoder_image_x_exr', 'encoder_image_vnd_radiance'):
            self.assertIn(name, state.EFFECTORS)
        self.assertNotIn('encoder_model_x_3ds', state.EFFECTORS)        # 3DS читаем, не пишем (арх §6)
        self.assertEqual(state.ASSERTIONS, ('scene.is_content', 'scene.measure', 'scene.check_clean'))
        for name in state.ASSERTIONS:
            self.assertTrue(self.kernel.rules.kernel_assertion_exists_atomic(name), name)
        self.assertGreaterEqual(state.RENDER_PROCESSES, 1)
        self.assert_no_warnings(self.kernel)

    async def test_library_door_is_the_font_gate(self):
        host = importlib.import_module(f'modules.{MODULE}.lib.micro3d.core.host')
        door = host.get_host()
        self.assertTrue(getattr(door, 'font_gate', False))
        self.assertFalse(host.host_has('write_file'))          # записи у двери нет (арх §3.1)
        self.assertFalse(host.host_has('monotonic'))           # часов тоже: останова по времени модуль не зовёт

    async def test_unload_leaves_nothing(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.journal_gap'), ())

    async def test_no_state_in_a_snapshot(self):
        main = importlib.import_module(f'modules.{MODULE}.main')
        self.assertIsNone(main.get_i_state(None, None, lambda: ()))
        self.assertIsNone(main.get_p_state(None, None, lambda: (), None, ()))
