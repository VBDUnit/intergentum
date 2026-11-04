# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Видео-эффекторы на стенде (арх §9, §9.2): сведения, разбор контейнера, ключевые кадры с репликами субтитров,
субтитры текстом, маршрут «видео → кадры», многопроцессный декод в двери воркера.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from tests.stand.video_audio._support import VideoAudioStandCase


class VideoEffectorsStand(VideoAudioStandCase):
    async def test_info(self):
        info = await self.effector('analyzer_video_info').invoke_async(self.golden('video.mkv', 'video/x-matroska'))
        self.assertEqual((info['container'], info['width_px'], info['height_px']), ('mkv', 320, 240))
        self.assertAlmostEqual(info['duration_s'], 4.023, places=2)
        self.assertTrue(info['is_decodable'] and info['has_subtitles'])
        self.assertEqual([t['kind'] for t in info['tracks']], ['video', 'audio', 'subtitle'])
        rate = await self.effector('analyzer_video_frame_rate').invoke_async(self.golden('video.ts', 'video/mp2t'))
        self.assertAlmostEqual(rate['value'], 25.0, places=1)

    async def test_extract_audio_and_subtitles(self):
        out = await self.effector('converter_video_x_matroska_extract').invoke_async(
            self.golden('video.mkv', 'video/x-matroska'))
        kinds = [chunk.type_hint for chunk in out]
        self.assertIn(kinds[0], ('audio/aac', 'audio/mpeg', 'audio/ogg', 'audio/flac', 'audio/wav'),
                      'звук из видео — как есть, чанком своего кодека (решение владельца 03.11)')
        self.assertEqual(kinds[-1], 'text/plain')
        fmt = {'audio/aac': 'aac', 'audio/mpeg': 'mpeg', 'audio/ogg': 'ogg', 'audio/flac': 'flac',
               'audio/wav': 'wav'}[kinds[0]]
        raw = await self.effector(f'decoder_audio_{fmt}').invoke_async(out[0])
        self.assertAlmostEqual(self.pcm.info(raw)['duration_ms'], 4000.0, delta=100.0)
        self.assertIn('Hello', out[-1].text)

    async def test_extract_with_images(self):
        """Конвенция извлекателей: `with_images` — кадры картинкой первым выходом, не больше `max_images`."""
        out = await self.effector('converter_video_x_matroska_extract').invoke_async(
            self.golden('video.mkv', 'video/x-matroska'), {'with_images': True, 'max_images': 3})
        kinds = [chunk.type_hint for chunk in out]
        self.assertEqual(kinds[0], 'image/bgra8', kinds)
        self.assertTrue(kinds[1].startswith('audio/'), kinds)
        self.assertEqual(kinds[-1], 'text/plain')
        found, bounds = out[0].meta.find_visible('images.frame_bounds')
        self.assertTrue(1 <= len(bounds) <= 3, bounds)

    async def test_keyframes_with_captions(self):
        frames = await self.effector('converter_video_keyframes').invoke_async(
            self.golden('video.mkv', 'video/x-matroska'), {'count': 4})
        self.assertEqual(frames.type_hint, 'image/bgra8')
        found, raw = frames.meta.find_visible('images.raw')
        self.assertEqual((raw['width_px'], raw['height_px']), (320, 240))
        found, bounds = frames.meta.find_visible('images.frame_bounds')
        self.assertGreaterEqual(len(bounds), 1)
        found, captions = frames.meta.find_visible('frame_captions')
        self.assertTrue(found)
        self.assertTrue(any('Hello' in text for _, text in captions), captions)
        route = self.kernel.multimodal.kernel_find_route_non_atomic('video/mp4', 'image/bgra8')
        self.assertEqual(route.names, ('converter_video_keyframes',))

    async def test_subtitles_text(self):
        text = await self.effector('converter_video_subtitles').invoke_async(
            self.golden('video.mkv', 'video/x-matroska'))
        self.assertIn('[0:00:00.523 → 0:00:02.023] Hello', text.text)


class VideoAssertionsStand(VideoAudioStandCase):
    async def check_async(self, spec, argument):
        from kernel.rules import CheckContext
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)
        return await tree.check_async(argument, CheckContext(reason_depth=-1, language='en'))

    async def test_video_assertions(self):
        mkv = self.golden('video.mkv', 'video/x-matroska')
        self.assertIs(await self.check_async({'assert': 'video.is_decodable'}, mkv), True)
        self.assertIs(await self.check_async({'assert': 'video.has_subtitles'}, mkv), True)
        self.assertIn('no text subtitles',
                      str(await self.check_async({'assert': 'video.has_subtitles'}, self.golden('video.mp4', 'video/mp4'))))
        spec = {'assert': 'video.width', 'inner': {'assert': 'num.in_range', 'min': 320, 'max': 320}}
        self.assertIs(await self.check_async(spec, mkv), True)
        tree = {'assert': 'video.within_model_limits'}
        policy = {'chunk': mkv, 'type': 'video/x-matroska',
                  'model': {'limits': {'video': {'formats': ['video/x-matroska'], 'max_side': 200}}}}
        self.assertIn('frame side 320', str(await self.check_async(tree, policy)))
        policy['model']['limits']['video']['max_side'] = 640
        self.assertIs(await self.check_async(tree, policy), True)
        policy['model']['limits']['video']['formats'] = ['video/mp4']
        self.assertIn('does not take', str(await self.check_async(tree, policy)))


class VideoCompressStand(VideoAudioStandCase):
    async def test_keyframes_with_subtitles_text(self):
        """Сжатие ленты: видео → кадры + субтитры отдельным текстом (решение владельца 02.11)."""
        out = await self.effector('converter_video_keyframes_subtitles').invoke_async(
            self.golden('video.mkv', 'video/x-matroska'), {'count': 3})
        self.assertEqual([chunk.type_hint for chunk in out], ['image/bgra8', 'text/plain'])
        self.assertIn('Hello', out[1].text)
        alone = await self.effector('converter_video_keyframes_subtitles').invoke_async(
            self.golden('video.mp4', 'video/mp4'), {'count': 2})
        self.assertEqual([chunk.type_hint for chunk in (alone if isinstance(alone, list) else [alone])],
                         ['image/bgra8'])
