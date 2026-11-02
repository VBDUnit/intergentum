# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Распознавание звука и видео по байтам и грубая цена в токенах (арх §6, §9, §11): лживая подсказка не обманывает;
цена — длительность по шапке × коэффициент; утверждения распознавания синхронны.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.rules import CheckContext
from tests.stand.video_audio._support import VideoAudioStandCase

GOLDEN = (('voice.flac', 'audio/flac'), ('lecture.mp3', 'audio/mpeg'), ('clip.aac', 'audio/aac'),
          ('clip.ogg', 'audio/ogg'), ('video.mp4', 'video/mp4'), ('video.mkv', 'video/x-matroska'),
          ('video.ts', 'video/mp2t'))


class RecognizeStand(VideoAudioStandCase):
    def check(self, spec, argument):
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)
        return tree.check(argument, CheckContext(reason_depth=-1, language='en'))

    def recognized(self, name, chunk):
        ok, answer = self.effector(name).try_invoke(chunk)
        self.assertTrue(ok)
        return answer['value']

    async def test_recognition_by_bytes_not_by_hint(self):
        for name, hint in GOLDEN:
            chunk = self.golden(name, 'application/octet-stream')
            kind = 'video' if hint.startswith('video/') else 'audio'
            other = 'audio' if kind == 'video' else 'video'
            self.assertEqual(self.recognized(f'analyzer_{kind}_is_content', chunk), hint, name)
            self.assertIsNone(self.recognized(f'analyzer_{other}_is_content', chunk), name)
        wav = self.wav(hint='video/mp4')
        self.assertEqual(self.recognized('analyzer_audio_is_content', wav), 'audio/wav')
        self.assertEqual(self.recognized('analyzer_audio_wav_is_content', wav), 'audio/wav')
        self.assertIsNone(self.recognized('analyzer_audio_mpeg_is_content', wav))
        text = self.chunk(b'hello world, this is not media at all', None, 'txt')
        self.assertIsNone(self.recognized('analyzer_audio_is_content', text))
        self.assertIsNone(self.recognized('analyzer_video_is_content', text))

    async def test_tokens_by_duration(self):
        tokens = self.kernel.multimodal.kernel_get_chunk_tokens_non_atomic
        self.assertEqual(tokens(self.wav(seconds=2.0)), 64)            # 2 с × 32
        # Оглавление этого mp4 — в конце файла: по шапке длительность не узнать, оценка по весу и битрейту 2000 кбит/с.
        self.assertEqual(tokens(self.golden('video.mp4', 'video/mp4')), 99)
        mkv = tokens(self.golden('video.mkv', 'video/x-matroska'))
        self.assertTrue(1200 <= mkv <= 1210, mkv)
        mp3 = tokens(self.mp3(seconds=10.0))
        self.assertTrue(300 <= mp3 <= 340, mp3)

    async def test_recognition_assertions(self):
        wav, mp3, video = self.wav(hint=None), self.mp3(hint=None), self.golden('video.mkv')
        self.assertIs(self.check({'assert': 'audio.is_content'}, wav), True)
        self.assertIs(self.check({'assert': 'audio.is_encoded', 'lossy': 'lossless'}, wav), True)
        self.assertIn('lossy compression', str(self.check({'assert': 'audio.is_encoded', 'lossy': 'lossless'}, mp3)))
        self.assertIn('not raw audio but WAV', str(self.check({'assert': 'audio.is_pcm'}, wav)))
        self.assertIs(self.check({'assert': 'video.is_content'}, video), True)
        self.assertIn('is not audio', str(self.check({'assert': 'audio.is_content'}, video)))
