# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эффекторы модуля изображений на стенде (арх §9): распознавание по байтам при любой подсказке, показатели и токены
по шапке, декодер → кодировщик в пуле воркеров, мета сырья, доводчик, коллаж, конвертеры, генераторы.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.multimodal import EffectorRouteError
from tests._support.waiting import within
from tests.stand.images._support import ImagesStandCase


class RecognitionStand(ImagesStandCase):
    async def test_png_is_recognized_by_bytes_whatever_the_hint(self):
        chunk = self.chunk(self.lib.encode_png(self.frame()), 'image/bmp', 'bmp')
        detection = self.kernel.multimodal.kernel_detect_content_type_or_ambiguity_non_atomic(chunk)
        self.assertEqual(detection.content_type, 'image/png')
        ok, answer = self.effector('analyzer_image_is_content').try_invoke(chunk)
        self.assertTrue(ok)
        self.assertEqual(answer['value'], 'image/png')
        ok, answer = self.effector('analyzer_image_jpeg_is_content').try_invoke(chunk)
        self.assertEqual(answer['value'], None)

    async def test_measures_and_tokens_from_the_header(self):
        chunk = self.png(40, 30)
        for name, expected in (('analyzer_image_width', 40), ('analyzer_image_height', 30),
                               ('analyzer_image_area', 1200), ('analyzer_image_has_alpha', True)):
            ok, answer = self.effector(name).try_invoke(chunk)
            self.assertTrue(ok, name)
            self.assertEqual(answer['value'], expected, name)
        self.assertEqual(self.kernel.multimodal.kernel_get_chunk_tokens_non_atomic(chunk), 2)

    async def test_text_is_not_an_image(self):
        chunk = self.chunk(b'just some text bytes', None, 'txt')
        ok, answer = self.effector('analyzer_image_is_content').try_invoke(chunk)
        self.assertEqual(answer['value'], None)


class CodecStand(ImagesStandCase):
    async def test_decode_carries_geometry_in_meta_and_encodes_back(self):
        raw_chunk = await within(self.effector('decoder_image_png').invoke_async(self.png(5, 4)))
        self.assertEqual(raw_chunk.type_hint, 'image/bgra8')
        info = self.raw.info(raw_chunk)
        self.assertEqual((info['width_px'], info['height_px']), (5, 4))
        owners = {key.owner for key, _ in raw_chunk.meta.all_pairs_raw()}
        self.assertEqual(owners, {'images'})
        jpeg = await within(self.effector('encoder_image_jpeg').invoke_async(raw_chunk))
        self.assertEqual(jpeg.type_hint, 'image/jpeg')
        decoded = await self.image_of(jpeg)
        self.assertEqual((decoded.frames[0].meta.width, decoded.frames[0].meta.height), (5, 4))

    async def test_png_round_trip_is_lossless(self):
        frame = self.frame(6, 3)
        chunk = self.chunk(self.lib.encode_png(frame), 'image/png', 'png')
        raw_chunk = await within(self.effector('decoder_image_png').invoke_async(chunk))
        png = await within(self.effector('encoder_image_png').invoke_async(raw_chunk))
        self.assertEqual((await self.image_of(png)).frames[0].data, frame.data)

    async def test_router_builds_png_to_jpeg_from_our_effectors(self):
        route = self.kernel.multimodal.kernel_find_route_non_atomic('image/png', 'image/jpeg')
        self.assertEqual(tuple(route.names), ('decoder_image_png', 'encoder_image_jpeg'))

    async def test_gif_animation_decodes_all_frames(self):
        animation = self.lib.build_animation([self.frame(), self.frame(color=(0, 0, 255, 255))])
        chunk = self.chunk(self.lib.encode_gif(animation), 'image/gif', 'gif')
        raw_chunk = await within(self.effector('decoder_image_gif').invoke_async(chunk))
        self.assertEqual(self.raw.frame_count(raw_chunk), 2)
        apng = await within(self.effector('encoder_image_apng').invoke_async(raw_chunk))
        self.assertEqual((await self.image_of(apng)).meta.frame_count, 2)

    async def test_svg_renders_only_explicitly(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="10"><rect width="20" height="10" fill="red"/></svg>'
        chunk = self.chunk(svg, 'image/svg+xml', 'svg')
        with self.assertRaises(EffectorRouteError):          # вектор растеризуется только явным вызовом
            self.kernel.multimodal.kernel_find_route_non_atomic('image/svg+xml', 'image/png')
        raw_chunk = await within(self.effector('decoder_image_svg').invoke_async(chunk, {'width': 40}))
        self.assertEqual(self.raw.info(raw_chunk)['width_px'], 40)


class ProcessingStand(ImagesStandCase):
    async def test_fit_returns_the_same_chunk_when_within_limits(self):
        chunk = self.png(10, 10)
        result = await within(self.effector('processor_image_fit').invoke_async(chunk, {'max_side': 100}))
        self.assertEqual(result.id, chunk.id)

    async def test_fit_shrinks_to_the_strictest_limit(self):
        chunk = self.png(400, 200)
        result = await within(self.effector('processor_image_fit').invoke_async(
            chunk, {'max_side': 100, 'max_pixels': 1000, 'format': 'jpeg'}))
        self.assertEqual(result.type_hint, 'image/jpeg')
        frame = (await self.image_of(result)).frames[0].meta
        self.assertLessEqual(frame.width * frame.height, 1000)
        self.assertLessEqual(max(frame.width, frame.height), 100)

    async def test_collage_of_two_images_has_captions_and_fits_the_canvas(self):
        result = await within(self.effector('processor_image_collage').invoke_async(
            [self.png(50, 40), self.png(30, 30, (0, 255, 0, 255))], {'canvas_pixels': 20000}))
        self.assertEqual(result.type_hint, 'image/png')
        frame = (await self.image_of(result)).frames[0].meta
        self.assertLessEqual(frame.width * frame.height, 20000)

    async def test_collage_ages_on_the_next_round(self):
        """Рекурсия сжатия (арх §6 «.compress»): коллаж — обычная картинка, и фаза 1 следующего круга уменьшает его."""
        collage = await within(self.effector('processor_image_collage').invoke_async(
            [self.png(200, 160), self.png(120, 120, (0, 255, 0, 255))], {'canvas_pixels': 100000}))
        before = (await self.image_of(collage)).frames[0].meta
        shrunk = await within(self.effector('processor_image_fit').invoke_async(
            collage, {'factor': 2, 'max_side': 1000, 'max_pixels': 1000000}))
        after = (await self.image_of(shrunk)).frames[0].meta
        self.assertNotEqual(shrunk.id, collage.id)
        self.assertLessEqual(after.width * 2, before.width + 1)

    async def test_apply_runs_steps_in_one_pass(self):
        raw_chunk = await within(self.effector('decoder_image_png').invoke_async(self.png(20, 10)))
        made = await within(self.effector('processor_image_apply').invoke_async(raw_chunk, {'steps': [
            {'op': 'resize', 'width_px': 10, 'height_px': 5}, {'op': 'rotate', 'angle_deg': 90}, {'op': 'blur'}]}))
        info = self.raw.info(made)
        self.assertEqual((info['width_px'], info['height_px']), (5, 10))

    async def test_ascii_converter_gives_text(self):
        raw_chunk = await within(self.effector('decoder_image_png').invoke_async(self.png(20, 10)))
        text = await within(self.effector('converter_image_to_ascii').invoke_async(raw_chunk, {'cols': 10}))
        self.assertEqual(text.type_hint, 'text/plain')
        self.assertTrue(text.text.strip())

    async def test_chart_generator(self):
        made = await within(self.effector('generator_image_chart').invoke_async(
            {'series': [{'name': 'A', 'values': [1, 2, 3]}], 'width_px': 200, 'height_px': 100}))
        self.assertEqual(self.raw.info(made)['width_px'], 200)
