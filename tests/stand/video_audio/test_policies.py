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
        self.assertEqual(len(rules), 7)
        for rule in rules:
            self.tree(rule['when'])
            action = rule['action']
            if isinstance(action, dict) and action['kind'] == 'convert_direct':
                self.assertIsNotNone(self.effector(action['effector']), action)
        for item in self.load('.compress', 'video_audio.compress.toml')['contributions']:
            self.tree(item['action']['chunk_assertion'])
            self.assertIsNotNone(self.effector(item['action']['effector']), item['action'])

    async def first(self, chunk, hint, model):
        trees = [self.tree(rule['when']) for rule in self.load('.inference_politics', 'video_audio.toml')['conversion']]
        for number, tree in enumerate(trees, 1):
            if await self.kernel.rules.kernel_check_assertion_tree_async(
                    tree, {'chunk': chunk, 'type': hint, 'model': model}) is True:
                return number
        return None

    async def test_audio_chain(self):
        deaf = {'modalities': ['text', 'image']}
        hearing = {'modalities': ['text', 'audio'], 'limits': {'audio': {'sample_rates': [16000],
                                                                          'max_duration_sec': 1}}}
        wav = self.wav(seconds=2.0, rate=8000)
        self.assertEqual(await self.first(wav, 'audio/wav', deaf), 1)
        self.assertEqual(await self.first(wav, 'audio/wav', hearing), 2)
        raw = await self.effector('decoder_audio_wav').invoke_async(wav)
        self.assertEqual(await self.first(raw, raw.type_hint, hearing), 3)
        fit = await self.effector('processor_audio_fit').invoke_async(raw, hearing['limits']['audio'] | {
            'max_channels': 2, 'max_bytes': 0})
        self.assertEqual(await self.first(fit, fit.type_hint, hearing), 4)
        fitting = self.wav(seconds=0.5, rate=16000)
        self.assertIsNone(await self.first(fitting, 'audio/wav', hearing))

    async def test_video_chain(self):
        mp4 = self.golden('video.mp4', 'video/mp4')
        seeing = {'modalities': ['text', 'image', 'video'], 'limits': {'video': {'formats': ['video/mp4']}}}
        self.assertEqual(await self.first(mp4, 'video/mp4', seeing), 5)
        self.assertEqual(await self.first(mp4, 'video/mp4', {'modalities': ['text', 'image']}), 6)
        broken = self.chunk(b'\x00\x00\x00\x18ftypisom' + bytes(64), 'video/mp4', 'mp4')
        self.assertEqual(await self.first(broken, 'video/mp4', {'modalities': ['text']}), 7)
