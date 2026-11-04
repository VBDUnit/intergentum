# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы модуля видео и звука на стенде (арх §7): 24 тула, вход с чужой подсказкой, отказы текстом, результат — новый
чанк в формате входа (или wav), кадры — png маршрутом ядра (без модуля картинок на стенде — сырьё).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os

from tests.stand.video_audio._support import VideoAudioStandCase

TOOLS = ('audio_info', 'audio_keep_fragment', 'audio_delete_fragment', 'audio_convert', 'audio_concat', 'audio_merge',
         'audio_gain', 'audio_filter', 'audio_strip_silence', 'audio_silence', 'audio_spectrum', 'audio_spectrogram',
         'audio_generate', 'audio_dtmf', 'audio_measure', 'audio_compare', 'audio_summarize', 'video_info', 'video_frame', 'video_frames', 'video_storyboard',
         'video_subtitles', 'video_extract_audio', 'video_audio_text')


class ToolsStand(VideoAudioStandCase):
    async def audio_of(self, chunk):
        return self.audio.decode(bytes(await chunk.read_all_async()))

    async def test_registered(self):
        self.assertEqual(sorted(self.state.TOOLS), sorted(TOOLS))

    async def test_info_and_fragments(self):
        (answer,) = await self.answer('audio_info', audio=(self.wav(seconds=2.0, rate=8000, hint='application/octet-stream'),))
        self.assertIn('0:00:02.000', answer.text)
        self.assertIn('8000', answer.text)
        (kept,) = await self.answer('audio_keep_fragment', audio=(self.wav(seconds=2.0),), **{'from': '0.5', 'to': '1.5'})
        self.assertEqual(kept.type_hint, 'audio/wav')
        self.assertEqual((await self.audio_of(kept)).tracks[0].sample_count, 8000)
        (cut,) = await self.answer('audio_delete_fragment', audio=(self.mp3(seconds=2.0),), **{'from': '0:00:00.5'},
                                   length='1')
        self.assertEqual(cut.type_hint, 'audio/mpeg')
        (refusal,) = await self.answer('audio_delete_fragment', audio=(self.wav(),), **{'from': '0.1'})
        self.assertIn('exactly one of the two', refusal.text)
        (refusal,) = await self.answer('audio_info', audio=(self.chunk(b'not audio at all' * 10, 'audio/wav'),))
        self.assertIn('is not audio', refusal.text)

    async def test_edits(self):
        (louder,) = await self.answer('audio_gain', audio=(self.wav(amplitude=0.1),), db='6')
        self.assertAlmostEqual(self.audio.peak_db(await self.audio_of(louder)), -14.0, delta=0.5)
        (filtered,) = await self.answer('audio_filter', audio=(self.wav(),), kind='lowpass', frequency='200')
        self.assertEqual(filtered.type_hint, 'audio/wav')
        (eq,) = await self.answer('audio_filter', audio=(self.wav(),), kind='eq', frequency='440:-6,1000:3')
        self.assertEqual(eq.type_hint, 'audio/wav')
        (mp3,) = await self.answer('audio_convert', audio=(self.wav(rate=8000),), format='mp3', sample_rate='16000')
        self.assertEqual(self.audio.probe(bytes(await mp3.read_all_async())).sample_rate, 16000)
        (joined,) = await self.answer('audio_concat', audio=(self.wav(seconds=0.5), self.wav(seconds=0.5)), gap='0.5')
        self.assertEqual((await self.audio_of(joined)).tracks[0].sample_count, 12000)
        (stereo,) = await self.answer('audio_merge', audio=(self.wav(), self.wav(freq=880)))
        self.assertEqual(len((await self.audio_of(stereo)).tracks), 2)
        (tone,) = await self.answer('audio_generate', wave='square', frequency='300', seconds='0.5')
        self.assertEqual(tone.type_hint, 'audio/wav')

    async def test_silence_and_analysis(self):
        sound = self.audio.concat([self.sound(seconds=1.0), self.audio.pad(self.sound(seconds=0.5), 2000, 0,
                                                                            units='ms')])
        chunk = self.chunk(self.audio.encode(sound, 'wav'), 'audio/wav', 'wav')
        (listing,) = await self.answer('audio_silence', audio=(chunk,))
        self.assertIn('0:00:01.000 – 0:00:03.000: silence', listing.text)
        (stripped,) = await self.answer('audio_strip_silence', audio=(chunk,))
        self.assertAlmostEqual((await self.audio_of(stripped)).tracks[0].sample_count, 12000, delta=400)
        (spectrum,) = await self.answer('audio_spectrum', audio=(self.wav(),))
        self.assertIn('dominant frequency: 44', spectrum.text)
        (text,) = await self.answer('audio_spectrogram', audio=(self.wav(),), **{'as': 'text'})
        self.assertIn('spectrogram', text.text)
        (image,) = await self.answer('audio_spectrogram', audio=(self.wav(),))
        self.assertIn(image.type_hint, ('image/png', 'image/bgra8'))
        (dtmf,) = await self.answer('audio_dtmf', audio=(self.wav(),))
        self.assertIn('DTMF', dtmf.text)

    async def test_video_tools(self):
        mkv = self.golden('video.mkv', 'application/octet-stream')
        (info,) = await self.answer('video_info', video=(mkv,))
        self.assertIn('320x240', info.text)
        self.assertIn('subtitle srt', info.text)
        (frame,) = await self.answer('video_frame', video=(mkv,), at='1.5')
        self.assertIn(frame.type_hint, ('image/png', 'image/bgra8'), getattr(frame, 'text', None))
        frames = await self.answer('video_frames', video=(mkv,), times='0.5, 1.5, 2.5')
        self.assertEqual(len(frames), 3)
        (refusal,) = await self.answer('video_frames', video=(mkv,), to='4', step='0.1')
        self.assertIn('at most 32', refusal.text)
        (board,) = await self.answer('video_storyboard', video=(mkv,), count='4')
        self.assertIn(board.type_hint, ('image/png', 'image/bgra8'))
        (subs,) = await self.answer('video_subtitles', video=(mkv,))
        self.assertIn('Hello', subs.text)
        (wav,) = await self.answer('video_extract_audio', video=(mkv,), to='2')
        self.assertEqual(wav.type_hint, 'audio/wav')
        self.assertAlmostEqual(len((await self.audio_of(wav)).tracks[0].samples) / 2 / 44100, 2.0, delta=0.1)
        (kept,) = await self.answer('video_extract_audio', video=(mkv,), to='2', format='copy')
        self.assertIn(kept.type_hint, ('audio/aac', 'audio/mpeg', 'audio/ogg', 'audio/flac', 'audio/wav'),
                      'format=copy — дорожка в её кодеке, без перекодирования')
        self.assertLess(kept.size, wav.size)
        (refusal,) = await self.answer('video_extract_audio', video=(mkv,), format='copy', dest='out.xyz.m4a')
        self.assertIn('as is it is written to a', refusal.text)
        (text,) = await self.answer('video_audio_text', video=(mkv,))
        self.assertIn('spectrogram', text.text)
        (refusal,) = await self.answer('video_info', video=(self.wav(),))
        self.assertIn('is not a video', refusal.text)


class FramesLimitSettingStand(VideoAudioStandCase):
    """Предел кадров за вызов `video_frames` — настройка `[frames].max_per_call` (решение владельца 03.11), а не число в
    коде: текущий файл настроек оператора (папка настроек пользователя) задаёт 4 — тело и описание тула берут 4; права
    стоковой роли держат список времён на умолчании схемы."""

    async def asyncSetUp(self):
        from kernel.launch_config import LaunchConfiguration
        from tests._support import world
        from tests._support.settings import current_settings_path
        folder = self.tmp_dir('va-frames-settings-')
        path = current_settings_path(folder, 'video_audio')
        world.makedirs(os.path.dirname(path))
        world.write_text(path, '[frames]\nmax_per_call = 4\n')
        self.OVERRIDES = {'launch': LaunchConfiguration(settings_dir=folder)}
        await super().asyncSetUp()

    async def test_the_body_and_the_description_take_the_setting(self):
        self.assertEqual(self.state.SETTINGS.frames.max_per_call, 4)
        found = self.kernel.tools.kernel_find_tool_atomic('video_frames', False)
        self.assertIn('At most 4 frames per call', str(found[0].description))
        mkv = self.golden('video.mkv', 'application/octet-stream')
        frames = await self.answer('video_frames', video=(mkv,), times='0.5, 1, 1.5, 2')
        self.assertEqual(len(frames), 4)
        (refusal,) = await self.answer('video_frames', video=(mkv,), times='0.5, 1, 1.5, 2, 2.5')
        self.assertIn('at most 4', refusal.text)

    async def test_default_is_one_truth_for_settings_and_rights(self):
        """`#@ default` и значение в `settings.toml` поставки, умолчание схемы и предел прав роли — одно число."""
        import importlib
        import tomllib
        from tests._support import world
        from tests.base import ROOT
        schema = importlib.import_module('modules.video_audio.schema')
        default = schema.FramesSettings().max_per_call
        text = world.read_text(os.path.join(ROOT, 'modules', 'video_audio', 'settings.toml'))
        self.assertEqual(tomllib.loads(text)['frames']['max_per_call'], default)
        section = text.split('[frames]', 1)[1].split('\n[', 1)[0]
        self.assertIn(f'#@ default = {default}\n', section)
        self.assertIn('#@ help = { ru = ', section)
        # Генератор берёт `modules.video_audio` — импорт после загрузки: пакет уже копия стенда.
        self.assertEqual(importlib.import_module('tools.rights_trees.video_audio').FRAMES_PER_CALL, default)
