# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения о звуке на стенде (арх §11): сведения синхронно по шапке и мете, показатели по отсчётам асинхронно,
дорожки, пределы модели над словарём политики.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.rules import CheckContext
from tests.stand.video_audio._support import VideoAudioStandCase


class AudioAssertionsStand(VideoAudioStandCase):
    def tree(self, spec):
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)

    def check(self, spec, argument):
        return self.tree(spec).check(argument, CheckContext(reason_depth=-1, language='en'))

    async def check_async(self, spec, argument):
        return await self.tree(spec).check_async(argument, CheckContext(reason_depth=-1, language='en'))

    async def test_details_are_synchronous(self):
        wav = self.wav(seconds=2.0, rate=16000, channels=2)
        spec = {'assert': 'audio.sample_rate', 'inner': {'assert': 'num.in_range', 'min': 16000, 'max': 16000}}
        self.assertTrue(self.tree(spec).is_sync_allowed)
        self.assertIs(self.check(spec, wav), True)
        self.assertIs(self.check({'assert': 'audio.track_count', 'inner': {'assert': 'num.in_range', 'min': 2,
                                                                          'max': 2}}, wav), True)
        self.assertIsNot(self.check({'assert': 'audio.duration', 'inner': {'assert': 'num.in_range', 'min': 0, 'max': 1000}},
                                    wav), True)

    async def test_samples_are_asynchronous(self):
        wav = self.wav(seconds=1.0, amplitude=0.5)
        spec = {'assert': 'audio.peak_db', 'inner': {'assert': 'num.in_range', 'min': -7, 'max': -5}}
        self.assertIs(await self.check_async(spec, wav), True)
        spec = {'assert': 'audio.dominant_frequency', 'inner': {'assert': 'num.in_range', 'min': 430, 'max': 450}}
        self.assertIs(await self.check_async(spec, wav), True)
        spec = {'assert': 'audio.tracks_all', 'inner': {'assert': 'dict.value_asserts', 'key': 'sample_rate',
                                                         'inner': {'assert': 'num.in_range', 'min': 8000,
                                                                   'max': 8000}}}
        self.assertIs(await self.check_async(spec, wav), True)
        spec = {'assert': 'audio.silence_seconds', 'inner': {'assert': 'num.in_range', 'min': 0, 'max': 0.1}}
        self.assertIs(await self.check_async(spec, wav), True)

    async def test_within_model_limits(self):
        wav = self.wav(seconds=2.0, rate=8000)
        tree = {'assert': 'audio.within_model_limits'}
        policy = {'chunk': wav, 'model': {'limits': {'audio': {'sample_rates': [8000], 'max_duration_sec': 5}}}}
        self.assertIs(self.check(tree, policy), True)
        policy['model']['limits']['audio']['max_duration_sec'] = 1
        self.assertIn('over the model limit', str(self.check(tree, policy)))
        policy = {'chunk': wav, 'model': {}}
        self.assertIn('not one the model takes', str(self.check(tree, policy)))
