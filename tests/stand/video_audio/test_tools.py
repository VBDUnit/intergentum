# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы модуля видео и звука на стенде (арх §7): 24 тула, вход с чужой подсказкой, отказы текстом, результат — новый
чанк в формате входа (или wav), кадры — png маршрутом ядра (без модуля картинок на стенде — сырьё).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import importlib
import os

from kernel.multimodal import (EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY, AsyncSingleShotSession, EffectorInputError,
                               Encoder, Processor)
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, as_module
from tests.stand.video_audio._support import BEFORE_DELETE, MODULE, VideoAudioStandCase

TOOLS = ('audio_info', 'audio_keep_fragment', 'audio_delete_fragment', 'audio_convert', 'audio_concat', 'audio_merge',
         'audio_gain', 'audio_filter', 'audio_strip_silence', 'audio_silence', 'audio_spectrum', 'audio_spectrogram',
         'audio_generate', 'audio_dtmf', 'audio_measure', 'audio_compare', 'audio_summarize', 'video_info', 'video_frame', 'video_frames', 'video_storyboard',
         'video_subtitles', 'video_extract_audio', 'video_audio_text')


class _StoryboardInputRefusal(AsyncSingleShotSession):
    async def process(self, chunk, parameters):
        raise EffectorInputError(f'images.storyboard_input_limit:{chunk.size}:1024')


class _BrokenStoryboardEncoder(AsyncSingleShotSession):
    async def process(self, chunk, parameters):
        raise RuntimeError('private encoder diagnostic')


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
        self.assertIn('audio #0', info.text)
        self.assertIn('subtitle #0 srt', info.text)
        (frame,) = await self.answer('video_frame', video=(mkv,), at='1.5')
        self.assertIn(frame.type_hint, ('image/png', 'image/bgra8'), getattr(frame, 'text', None))
        frames = await self.answer('video_frames', video=(mkv,), times='0.5, 1.5, 2.5')
        self.assertEqual([frame.type_hint for frame in frames], ['text/plain', 'image/bgra8'] * 3)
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
        found, packets = kept.meta.find_visible(self.pcm.VIDEO_TRACK_KEY)
        self.assertTrue(found)
        self.assertEqual(packets['index'], 0)
        self.assertAlmostEqual(packets['packet_end_s'], 2.0, delta=0.024)
        (refusal,) = await self.answer('video_extract_audio', video=(mkv,), format='copy', dest='out.xyz.m4a')
        self.assertIn('as is it is written to a', refusal.text)
        (text,) = await self.answer('video_audio_text', video=(mkv,))
        self.assertIn('spectrogram', text.text)
        (window,) = await self.answer('video_audio_text', video=(mkv,), **{'from': '1.123', 'to': '1.627'})
        self.assertIn('Track #0. Video time: 0:00:01.123 – 0:00:01.627', window.text)
        (missing,) = await self.answer('video_audio_text', video=(mkv,), track='12')
        self.assertIn('there is no audio track 12', missing.text)
        self.assertIn('#0 aac', missing.text)
        (refusal,) = await self.answer('video_info', video=(self.wav(),))
        self.assertIn('is not a video', refusal.text)

    async def test_video_info_names_unknown_measurements_alongside_known_ones(self):
        mkv = await self.mkv_with_unknown_measurements()
        (info,) = await self.answer('video_info', video=(mkv,))
        for field in ('duration', 'frame', 'frame rate'):
            self.assertIn(f'{field}: cannot be determined', info.text)
        self.assertIn('frames decodable: no', info.text)
        self.assertIn('video #0 vp8', info.text)
        (audio,) = await self.answer('video_extract_audio', video=(mkv,))
        self.assertEqual(audio.type_hint, 'audio/wav')
        self.assertIsNone(self.pcm.attached_timeline(audio)['source_duration_ms'])
        self.assertAlmostEqual((await self.audio_of(audio)).total_duration_ms, 4000, delta=100)
        self.assert_no_warnings(self.kernel)

    async def test_video_frames_step_excludes_end_and_invalid_crops_refuse(self):
        video = self.golden('video.mp4', 'video/mp4')
        for value, reason in (('20x10+1', 'Give crop as WxH'), ('20x10+301+0', 'outside the selected frame')):
            (refusal,) = await self.answer('video_frames', video=(video,), times='0.1', crop=value)
            self.assertIn(reason, refusal.text)

        parts = await self.answer('video_frames', video=(video,), to='0.6', step='0.1', crop='20x10')
        self.assertEqual([part.type_hint for part in parts], ['text/plain', 'image/bgra8'] * 6)
        for label, frame in zip(parts[::2], parts[1::2]):
            found, raw = frame.meta.find_visible('images.raw')
            self.assertTrue(found)
            self.assertEqual((raw['width_px'], raw['height_px']), (20, 10))
            self.assertIn('frame time', label.text)
        self.assertIn('requested 0:00:00.500', parts[-2].text)
        self.assert_no_warnings(self.kernel)

    async def test_raw_h264_does_not_report_the_default_decode_clock_as_metadata(self):
        # Два синтетических кадра 16x16 из x264, SPS без VUI, без контейнера и его таймкодов.
        samples = bytes.fromhex('000000016742c00ada79 0000000168ce0fc8 '
                                '000000016588843a2628000902e0 00000001419a2010a5')
        video = self.chunk(samples, 'video/h264', 'h264')
        (info,) = await self.answer('video_info', video=(video,))
        self.assertIn('duration: cannot be determined', info.text)
        self.assertIn('frame rate: cannot be determined', info.text)
        self.assertIn('frames: 2', info.text)
        label, frame = await self.answer('video_frames', video=(video,), times='0.055')
        self.assertIn('requested 0:00:00.055 · frame time cannot be determined', label.text)
        self.assertEqual(frame.type_hint, 'image/bgra8')
        messages = await self.call('video_storyboard', video=(video,), count='1')
        (storyboard,) = messages[-1].chunks
        self.assertEqual(storyboard.meta.find_visible('frame_captions'), (True, [[None, '']]))
        ((preview_label, preview),) = [msg.chunks for msg in messages[1:-1] if len(msg.chunks) == 2]
        self.assertEqual(preview.type_hint, 'image/png')
        self.assertEqual(preview_label.text, 'Frame 1 · cannot be determined')
        self.assert_no_warnings(self.kernel)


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

            def has_labels(top, bottom, left, right):
                stride = shape.width * 4
                return any(data[row * stride + x * 4] > 165 for row in range(top, bottom)
                           for x in range(left, right))

            for channel in range(channels):
                top = shape.top + channel * (band_height + 1)
                bottom = shape.top + plot_height if channel == channels - 1 else top + band_height
                self.assertTrue(has_labels(top, bottom, 3 * shape.font, shape.left - 10),
                                f'{channels} channels, missing frequency labels for channel {channel}')
                self.assertTrue(has_labels(top, bottom, 0, 3 * shape.font),
                                f'{channels} channels, missing channel number {channel}')
            if channels == 2:
                sound.extra['time_origin_ms'] = 0
                beginning = await render.invoke_async(self.pcm.to_chunk(sound),
                                                       {'canvas_pixels': pixels, 'axes': True})
                data_at_zero = bytes(await beginning.read_all_async())
                header = shape.top * shape.width * 4
                footer = (shape.top + plot_height) * shape.width * 4
                self.assertNotEqual(data[:header], data_at_zero[:header])
                self.assertEqual(data[header:footer], data_at_zero[header:footer])
                self.assertNotEqual(data[footer:], data_at_zero[footer:])

    async def test_ascii_uses_the_actual_short_profile_boundary(self):
        for ms in (499, 500, 501):
            (report,) = await self.answer('audio_spectrogram', audio=(self.wav(seconds=0.7),),
                                          **{'as': 'text', 'to': str(ms / 1000)})
            self.assertIn('time = start of the row', report.text)
            self.assertEqual('# profile: short sound' in report.text, ms < 500)
            self.assertIn('"." is below', report.text)

    async def test_ascii_legend_describes_the_current_level_and_channel_view(self):
        ceilings = []
        for amplitude in (0.5, 0.05):
            (report,) = await self.answer('audio_spectrogram', audio=(self.wav(amplitude=amplitude),),
                                          **{'as': 'text'})
            ceiling = next(line for line in report.text.splitlines() if line.startswith('# Ceiling '))
            ceilings.append(float(ceiling.split()[2]))
            self.assertIn('contains adjacent bands, one cell per position', report.text)
            self.assertNotIn('bal =', report.text)
            self.assertNotIn('corr =', report.text)
        self.assertAlmostEqual(ceilings[0] - ceilings[1], 20.0, delta=0.2)

        (stereo,) = await self.answer('audio_spectrogram', audio=(self.wav(channels=2),), **{'as': 'text'})
        self.assertIn('2 channels, power averaged', stereo.text)
        self.assertIn('bal =', stereo.text)
        self.assertIn('corr =', stereo.text)
        (silent,) = await self.answer('audio_spectrogram', audio=(self.wav(amplitude=0),), **{'as': 'text'})
        self.assertIn('digital silence', silent.text)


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

    async def test_storyboard_names_the_input_limit_after_showing_the_previews(self):
        with as_module('tester'):
            self.kernel.multimodal.kernel_register_effector_atomic(Processor(
                name='processor_image_storyboard', session=_StoryboardInputRefusal, types=('image/bgra8',),
                execution=EXECUTION_IN_PROCESS_ONLY, max_duration=5.0))
        video = self.golden('video.mkv', 'video/x-matroska')
        messages = await self.call('video_storyboard', video=(video,), count='12')
        preview_indexes = [index for index, message in enumerate(messages)
                           if any(chunk.type_hint == 'image/png' for chunk in message.chunks)]
        count = len(preview_indexes)
        self.assertGreater(count, 0)
        self.assertLess(count, 12)
        self.assertIn(f'Frames extracted ({count}). Assembling the storyboard.',
                      [chunk.text for message in messages[preview_indexes[-1] + 1:-1] for chunk in message.chunks])
        (answer,) = messages[-1].chunks
        self.assertIn(f'Frames extracted ({count}). Storyboard assembly failed.', answer.text)
        self.assertIn('Raw frames take 1228800 bytes and the read limit is 1024 bytes.', answer.text)
        self.assert_no_warnings(self.kernel)

    async def test_storyboard_names_the_encoding_stage_without_worker_details(self):
        with as_module('tester'):
            self.kernel.multimodal.kernel_register_effector_atomic(Encoder(
                name='encoder_storyboard_test_png', session=_BrokenStoryboardEncoder,
                input_types=('image/bgra8',), output_types=('image/png',), execution=EXECUTION_POOL_ONLY,
                routable=True, lossy=False, lossless_compression=True, lossy_compression=False, max_duration=10.0))
        video = self.golden('video.mkv', 'video/x-matroska')
        (answer,) = await self.answer('video_storyboard', video=(video,), count='1')
        self.assertEqual(answer.text, 'Frames extracted (1). Could not encode the result as PNG. '
                                     'Diagnostics are available to the operator.')
        self.assertTrue(any('private encoder diagnostic' in str(notice.payload)
                            for notice in self.notifications(self.kernel, code='errors.reported')))

    async def test_storyboard_names_the_extraction_stage_for_unreadable_frames(self):
        video = self.chunk(b'\x00\x00\x00\x18ftypisom' + bytes(64), 'video/mp4', 'mp4')
        (answer,) = await self.answer('video_storyboard', video=(video,), count='4')
        self.assertIn('Frame extraction failed.', answer.text)
        self.assertIn('the frames of this video cannot be decoded', answer.text)
        self.assert_no_warnings(self.kernel)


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


class FrameSamplesStand(VideoAudioStandCase):
    MODULES = (MODULE, 'images')
    OVERRIDES = {'multimodal_pool_max_workers': 1}

    async def test_cropped_pngs_preserve_requested_order_duplicates_and_actual_times(self):
        microimg = importlib.import_module(f'modules.{MODULE}.lib.microimg')
        video = self.golden('video.mp4', 'video/mp4')
        first_call = '1.531,0.519,1.531'
        frames = await self.answer('video_frames', video=(video,), times=first_call, crop='57x39+3+5')
        self.assertEqual([part.type_hint for part in frames], ['text/plain', 'image/png'] * 3)
        for index, (request, actual) in enumerate((('1.531', '1.520'), ('0.519', '0.480'), ('1.531', '1.520'))):
            label, frame = frames[2 * index:2 * index + 2]
            self.assertIn(f'Frame {index + 1} · requested 0:00:0{request} · frame time 0:00:0{actual}', label.text)
            (original,) = await self.answer('video_frame', video=(video,), at=request, exact='true')
            expected = microimg.crop(microimg.decode(bytes(await original.read_all_async())), (3, 5, 57, 39))
            made = microimg.decode(bytes(await frame.read_all_async()))
            self.assertEqual((made.meta.width, made.meta.height), (57, 39))
            self.assertEqual(made.frames[0].data, expected.frames[0].data)
        self.assert_no_warnings(self.kernel)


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
        self.assertIn('At most 4 frames', str(found[0].description))
        mkv = self.golden('video.mkv', 'application/octet-stream')
        frames = await self.answer('video_frames', video=(mkv,), times='0.5, 1, 1.5, 2')
        self.assertEqual(len(frames[1::2]), 4)
        (refusal,) = await self.answer('video_frames', video=(mkv,), times='0.5, 1, 1.5, 2, 2.5')
        self.assertIn('at most 4', refusal.text)

    async def test_default_is_one_truth_for_settings_and_rights(self):
        """`#@ default` и значение в `settings.toml` поставки, умолчание схемы и предел прав роли — одно число."""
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
