# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы модуля видео и звука на стенде (арх §7): 24 тула, вход с чужой подсказкой, отказы текстом, результат — новый
чанк в формате входа (или wav), кадры — png маршрутом ядра (без модуля картинок на стенде — сырьё).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import os

from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, as_module
from tests.stand.video_audio._support import BEFORE_DELETE, MODULE, VideoAudioStandCase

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


class SpectrogramAxesStand(VideoAudioStandCase):
    async def test_png_defaults_to_axes_and_false_preserves_the_converter_output(self):
        wav = self.wav(seconds=0.04)
        raw = await self.effector('decoder_audio_wav').invoke_async(wav)
        (labelled,) = await self.answer('audio_spectrogram', audio=(wav,))
        (plain,) = await self.answer('audio_spectrogram', audio=(wav,), axes='false')
        baseline = await self.effector('converter_audio_spectrogram').invoke_async(raw)
        self.assertEqual(await plain.read_all_async(), await baseline.read_all_async())
        self.assertNotEqual(await labelled.read_all_async(), await plain.read_all_async())

    async def test_each_channel_has_frequency_labels_and_window_gets_source_time(self):
        from modules.video_audio.effectors import spectrogram_axes
        from modules.video_audio.effectors.audio_analysis import canvas

        pixels = 65536
        render = self.effector('converter_audio_spectrogram')
        width, height = canvas(pixels)
        for channels in (2, 5, 10):
            sound = self.sound(seconds=0.04, channels=channels, freq=110)
            sound.extra['time_origin_ms'] = 5000
            raw = self.pcm.to_chunk(sound)
            image = await render.invoke_async(raw, {'canvas_pixels': pixels, 'axes': True})
            shape = spectrogram_axes.layout(width, height, pixels, channels)
            self.assertLessEqual(shape.width * shape.height, pixels)
            data = bytes(await image.read_all_async())
            plot_height = shape.plot_size[1]
            band_height = (plot_height - channels + 1) // channels
            for channel in range(channels):
                top = shape.top + channel * (band_height + 1)
                bottom = shape.top + plot_height if channel == channels - 1 else top + band_height
                row_bytes = shape.width * 4
                self.assertTrue(any(bytes(spectrogram_axes.INK) in data[row * row_bytes:
                                                                       row * row_bytes + (shape.left - 10) * 4]
                                    for row in range(top, bottom)), f'{channels} channels, missing label {channel}')
            if channels == 2:
                sound.extra['time_origin_ms'] = 0
                beginning = await render.invoke_async(self.pcm.to_chunk(sound),
                                                       {'canvas_pixels': pixels, 'axes': True})
                data_at_zero = bytes(await beginning.read_all_async())
                footer = (shape.top + plot_height) * shape.width * 4
                self.assertEqual(data[:footer], data_at_zero[:footer])
                self.assertNotEqual(data[footer:], data_at_zero[footer:])


class StoryboardStand(VideoAudioStandCase):
    OVERRIDES = {'multimodal_pool_max_workers': 1, 'globals_pause_poll_period': 0.05}

    async def test_previews_and_final_use_the_same_selection(self):
        video = self.golden('video.mkv', 'video/x-matroska')
        expected = await self.effector('converter_video_keyframes').invoke_async(video, {'count': 12})
        messages = await self.call('video_storyboard', video=(video,), count='12')
        (final,) = messages[-1].chunks
        self.assertEqual(final.type_hint, 'image/bgra8')
        self.assertEqual(await final.read_all_async(), await expected.read_all_async())
        for key in ('images.frame_bounds', 'frame_captions'):
            self.assertEqual(final.meta.find_visible(key), expected.meta.find_visible(key))
        previews = [msg.chunks for msg in messages[1:-1] if len(msg.chunks) == 2]
        times = expected.meta.find_visible('frame_captions')[1]
        self.assertGreater(len(times), 1)
        self.assertLess(len(times), 12, 'several sampling points select the same key frame')
        self.assertEqual(len(previews), len(times))
        from modules.video_audio.tools.common import clock

        for index, ((label, preview), (seconds, _)) in enumerate(zip(previews, times), 1):
            self.assertEqual(label.text, f'Frame {index} · {clock(seconds)}')
            self.assertEqual(preview.type_hint, 'image/png')
            self.assertEqual(bytes(await preview.read_async(0, 8)), b'\x89PNG\r\n\x1a\n')

    async def test_first_preview_arrives_while_running_and_cancel_releases_stream(self):
        video = self.golden('video.mkv', 'video/x-matroska')
        launched, previews = [], []
        feeds = {}

        def pause_after_preview(payload):
            if launched and payload.activity_id == launched[0] and any(
                    chunk.type_hint == 'image/png' for chunk in payload.message.chunks_non_atomic()):
                previews.append(payload.message.id)
                if len(previews) == 1:
                    self.kernel.globals.kernel_pause_world_atomic()

        def capture_feed(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['final'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(launched[0]).messages

        self.subscribe(self.kernel, 'after_kernel_add_message_atomic', pause_after_preview)
        self.subscribe(self.kernel, BEFORE_DELETE, capture_feed)
        finished = self.collect(self.kernel, TOOL_FINISHED)
        activity = self.launch(self.kernel, self.root, 'video_storyboard', (('video', (video,)), ('count', '12')))
        launched.append(activity)
        try:
            self.assertTrue(await self.wait_for(lambda: bool(previews)))
            self.assertTrue(self.kernel.globals.kernel_is_world_paused_atomic())
            self.assertTrue(self.kernel.activities.kernel_activity_exists_atomic(activity))
            await asyncio.sleep(0.15)
            self.assertEqual(len(previews), 1)
            self.assertFalse(any(event.activity_id == activity for event in finished))
            with as_module('tester'):
                await asyncio.wait_for(self.kernel.activities.kernel_delete_activity_async(activity), 4.0)
            self.assertEqual(len(previews), 1)
            self.assertFalse(any(chunk.type_hint == 'image/bgra8' for msg in feeds['final'] for chunk in msg.chunks))
        finally:
            self.kernel.globals.kernel_resume_world_atomic()
        (final,) = await self.answer('video_storyboard', video=(video,), count='1')
        self.assertEqual(final.type_hint, 'image/bgra8')


class StoryboardCollageStand(VideoAudioStandCase):
    MODULES = (MODULE, 'images')
    OVERRIDES = {'multimodal_pool_max_workers': 1}

    async def test_final_png_matches_the_existing_collage_pipeline(self):
        video = self.golden('video.mkv', 'video/x-matroska')
        raw = await self.effector('converter_video_keyframes').invoke_async(video, {'count': 12})
        sheet = await self.effector('processor_image_storyboard').invoke_async(raw)
        expected = await self.effector('encoder_image_png').invoke_async(sheet)
        (final,) = await self.answer('video_storyboard', video=(video,), count='12')
        self.assertEqual(final.type_hint, 'image/png')
        self.assertEqual(await final.read_all_async(), await expected.read_all_async())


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
