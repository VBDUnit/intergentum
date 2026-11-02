# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль видео и звука целиком на стенде (навык modules §13): загрузился — регистрации в реестрах; выгрузился — ни
одной своей регистрации и ни одного предупреждения об автоснятии; состояния в снимке нет; предел процессов декода.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib

from tests.stand.video_audio._support import MODULE, VideoAudioStandCase


class ModuleStand(VideoAudioStandCase):
    async def test_registrations(self):
        for name in self.state.EFFECTORS:
            self.assertTrue(self.kernel.multimodal.kernel_effector_exists_atomic(name), name)
        for name in ('get_audio_wav_tokens', 'get_audio_pcm_s16_tokens', 'get_video_x_matroska_tokens',
                     'analyzer_audio_is_content', 'analyzer_video_is_content', 'analyzer_audio_mpeg_is_content',
                     'analyzer_video_mp2t_is_content'):
            self.assertIn(name, self.state.EFFECTORS)
        for name in self.state.ASSERTIONS:
            self.assertTrue(self.kernel.rules.kernel_assertion_exists_atomic(name), name)
        self.assert_no_warnings(self.kernel)

    async def test_unload_leaves_nothing(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.journal_gap'), ())

    async def test_no_state_in_snapshots(self):
        main = importlib.import_module(f'modules.{MODULE}.main')
        self.assertIsNone(main.get_i_state(None, None, ()))
        self.assertIsNone(main.get_p_state(None, None, (), None, ()))

    async def test_decode_process_limit(self):
        main = importlib.import_module(f'modules.{MODULE}.main')
        self.assertEqual(main.decode_processes(-1, 8), 7)
        self.assertEqual(main.decode_processes(-20, 8), 1)
        self.assertEqual(main.decode_processes(0, 8), 8)
        self.assertEqual(main.decode_processes(3, 8), 3)
        self.assertEqual(main.decode_processes(30, 8), 8)
        self.assertGreaterEqual(self.state.DECODE_PROCESSES, 1)
