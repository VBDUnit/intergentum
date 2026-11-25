# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дополнения модуля к политикам инференса и сжатия (арх §6): эффекторы, названные в файлах, зарегистрированы,
деревья разбираются; цепочка правил инференса по состояниям чанка — какое правило срабатывает первым.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import tomllib

from tests.stand.video_audio._support import MODULE, VideoAudioStandCase, module_set


class PoliciesStand(VideoAudioStandCase):
    def load(self, *parts):
        with open(os.path.join(module_set(), MODULE, *parts), 'rb') as stream:
            return tomllib.load(stream)

    def tree(self, spec):
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)

    async def test_files_name_registered_effectors(self):
        rules = self.load('.inference_politics', 'video_audio.toml')['conversion']
        self.assertTrue(rules)
        for rule in rules:
            self.tree(rule['when'])
            for condition in ('result_when', 'final_when'):
                if condition in rule:
                    self.tree(rule[condition])
            action = rule['action']
            if isinstance(action, dict) and action['kind'] == 'convert_direct':
                self.assertIsNotNone(self.effector(action['effector']), action)
        for item in self.load('.compress', 'video_audio.compress.toml')['contributions']:
            self.tree(item['action']['chunk_assertion'])
            self.assertIsNotNone(self.effector(item['action']['effector']), item['action'])

    async def first(self, chunk, hint, model, economy=0, modules=('video_audio', 'images')):
        rules = self.load('.inference_politics', 'video_audio.toml')['conversion']
        policy = {'chunk': chunk, 'type': hint, 'model': model, 'accepts_type': hint in model['accepted_types'],
                  'economy': economy, 'modules': list(modules)}
        for rule in rules:
            if await self.kernel.rules.kernel_check_assertion_tree_async(self.tree(rule['when']), policy) is True:
                return rule['action']
        return None

    async def test_audio_chain(self):
        deaf = {'modalities': ['text'], 'accepted_types': ['text/plain']}
        hearing = {'accepted_types': ['text/plain', 'audio/wav'],
                   'limits': {'audio': {'sample_rates': [16000], 'max_duration_sec': 1}}}
        wav = self.wav(seconds=2.0, rate=8000)
        self.assertEqual(await self.first(wav, 'audio/wav', deaf), {'kind': 'convert_auto', 'target': 'audio/pcm_s16'})
        self.assertEqual(await self.first(wav, 'audio/wav', hearing), {'kind': 'convert_auto', 'target': 'audio/pcm_s16'})
        raw = await self.effector('decoder_audio_wav').invoke_async(wav)
        self.assertEqual(await self.first(raw, raw.type_hint, deaf),
                         {'kind': 'convert_direct', 'effector': 'converter_audio_spectrogram_text'})
        self.assertEqual((await self.first(raw, raw.type_hint, deaf, economy=2))['parameters'], {'rows': 24})
        self.assertEqual((await self.first(raw, raw.type_hint, hearing))['effector'], 'processor_audio_fit')
        fit = await self.effector('processor_audio_fit').invoke_async(raw, hearing['limits']['audio'] | {
            'max_channels': 2, 'max_bytes': 0})
        self.assertEqual(await self.first(fit, fit.type_hint, hearing), {'kind': 'convert_auto', 'target': 'audio/wav'})
        fitting = self.wav(seconds=0.5, rate=16000)
        self.assertEqual(await self.first(fitting, 'audio/wav', hearing), 'pass_through')

    async def test_video_chain(self):
        mp4 = self.golden('video.mp4', 'video/mp4')
        seeing = {'accepted_types': ['text/plain', 'image/png', 'video/mp4']}
        self.assertEqual(await self.first(mp4, 'video/mp4', seeing), 'pass_through')
        different_format = {'accepted_types': ['text/plain', 'image/png', 'video/webm']}
        self.assertEqual((await self.first(mp4, 'video/mp4', different_format))['effector'],
                         'converter_video_overview_frames')
        self.assertEqual((await self.first(mp4, 'video/mp4', different_format, modules=('video_audio',)))['effector'],
                         'converter_video_overview')
        self.assertEqual((await self.first(mp4, 'video/mp4', {'accepted_types': ['text/plain']}))['effector'],
                         'converter_video_overview')
