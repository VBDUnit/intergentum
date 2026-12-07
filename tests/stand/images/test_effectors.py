# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эффекторы модуля изображений на стенде (арх §9): распознавание по байтам при любой подсказке, показатели и токены
по шапке, декодер → кодировщик в пуле воркеров, мета сырья, доводчик, коллаж, конвертеры, генераторы.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import tomllib
from pathlib import Path

from tests.base import ROOT
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.multimodal import EffectorInputError, EffectorRouteError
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


class StoryboardInputLimitStand(ImagesStandCase):
    OVERRIDES = {'block_hash_check': False}

    async def test_storyboard_refuses_an_oversized_video_chunk_before_reading_it(self):
        limit = 1024 ** 3
        path = self.tmp_dir('large-raw-image-') + '/frames.raw'
        with open(path, 'wb') as stream:
            stream.truncate(limit + 1)
        chunk = await self.kernel.activities.kernel_create_binary_chunk_from_file_async(
            path, type_hint='image/bgra8', extension='raw')
        chunk.meta.set(AREA_SEMILOCAL, self.raw.RAW_KEY, {'source_format': 'video'})

        with self.assertRaises(EffectorInputError) as refused:
            await within(self.effector('processor_image_storyboard').invoke_async(chunk))
        self.assertEqual(refused.exception.text, f'images.storyboard_input_limit:{limit + 1}:{limit}')
        self.assert_no_warnings(self.kernel)


class ColdRecognitionStand(ImagesStandCase):
    OVERRIDES = {'block_header_size': 32}

    async def test_async_recognition_reads_a_cold_header(self):
        path = self.tmp_dir('cold-image') + '/image.png'
        with open(path, 'wb') as target:
            target.write(self.lib.encode_png(self.frame()) + bytes(10000))
        chunk = await self.kernel.activities.kernel_create_binary_chunk_from_file_async(path, want_cold=True)
        self.assertIsNone(chunk.try_read(0, 4096))
        result = await self.kernel.multimodal.kernel_detect_content_type_or_ambiguity_async(chunk)
        self.assertEqual(result.content_type, 'image/png')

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
    """Доводчик, коллаж и раскадровка — только сырьё → сырьё (арх §9, решение владельца 30.10)."""

    async def decoded(self, chunk):
        """Закодированный чанк → сырьё декодером модуля (так его строит маршрутизатор и цепочка сжатия)."""
        name = {'image/png': 'png', 'image/jpeg': 'jpeg', 'image/gif': 'gif'}[chunk.type_hint]
        return await within(self.effector(f'decoder_image_{name}').invoke_async(chunk))

    def size_of(self, raw_chunk):
        info = self.raw.info(raw_chunk)
        return info['width_px'], info['height_px']

    async def test_fit_returns_the_same_chunk_when_within_limits(self):
        chunk = await self.decoded(self.png(10, 10))
        result = await within(self.effector('processor_image_fit').invoke_async(chunk, {'max_side': 100}))
        self.assertEqual(result.id, chunk.id)

    async def test_fit_shrinks_to_the_strictest_limit(self):
        chunk = await self.decoded(self.png(400, 200))
        result = await within(self.effector('processor_image_fit').invoke_async(
            chunk, {'max_side': 100, 'max_pixels': 1000}))
        self.assertEqual(result.type_hint, chunk.type_hint, 'сырьё того же типа')
        width, height = self.size_of(result)
        self.assertLessEqual(width * height, 1000)
        self.assertLessEqual(max(width, height), 100)

    async def test_fit_bytes_are_the_raw_weight_with_a_margin(self):
        """Предел байт — вес сырья «ширина × высота × байт на пиксель» с запасом 2% (арх §6)."""
        chunk = await self.decoded(self.png(400, 200))
        bpp = self.lib.bytes_per_pixel(self.raw.info(chunk)['pixel_format'])
        result = await within(self.effector('processor_image_fit').invoke_async(chunk, {'max_bytes': 40000}))
        width, height = self.size_of(result)
        self.assertLessEqual(width * height * bpp * 1.02, 40000)
        self.assertLess(abs(width / height - 2), 0.1, 'пропорции сохранены')

    async def test_fit_refuses_encoded_input(self):
        with self.assertRaises(Exception):
            await within(self.effector('processor_image_fit').invoke_async(self.png(10, 10), {'max_side': 5}))

    def jpeg_turned(self, width, height, orientation):
        """jpeg с пометкой EXIF «повернуть» (тег 0x0112) — сегмент APP1 руками сразу за SOI."""
        import struct
        frame = self.lib.make_frame(width, height, 'bgra8', b''.join(
            bytes((0, 0, 255, 255)) * (width // 2) + bytes((255, 0, 0, 255)) * (width - width // 2)
            for _row in range(height)))
        data = self.lib.encode_jpeg(frame, quality=95)
        tiff = b'MM\x00*' + struct.pack('>I', 8) + struct.pack('>H', 1) + struct.pack('>HHIHH', 0x0112, 3, 1,
                                                                                       orientation, 0) + b'\0\0\0\0'
        app1 = b'Exif\x00\x00' + tiff
        return self.chunk(data[:2] + b'\xff\xe1' + struct.pack('>H', len(app1) + 2) + app1 + data[2:], 'image/jpeg',
                          'jpg')

    async def test_jpeg_decoder_turns_an_exif_rotated_photo_upright_by_default(self):
        """Поворот по EXIF — у декодера, умолчание «да» (решение владельца 30.10): сырьё маршрутизатора стоит прямо;
        снимок с пометкой 6 (повернуть на 90° по часовой) — красная половина слева уходит наверх."""
        chunk = self.jpeg_turned(40, 20, 6)
        raw_chunk = await within(self.effector('decoder_image_jpeg').invoke_async(chunk))
        frame = self.raw.from_bytes(raw_chunk, bytes(await raw_chunk.read_all_async())).frames[0]
        self.assertEqual((frame.meta.width, frame.meta.height), (20, 40))
        if frame.meta.pixel_format != 'bgra8':
            frame = self.lib.convert(frame, 'bgra8')
        pixel = lambda x, y: tuple(frame.data[(y * 20 + x) * 4:(y * 20 + x) * 4 + 4])     # b, g, r, a
        self.assertGreater(pixel(10, 5)[2], 200, 'красная половина — наверху')
        self.assertGreater(pixel(10, 34)[0], 200, 'синяя — внизу')
        as_is = await within(self.effector('decoder_image_jpeg').invoke_async(chunk, {'auto_orient': False}))
        self.assertEqual(self.size_of(as_is), (40, 20), 'тулам — файл как есть')

    async def test_collage_of_two_images_has_captions_and_fits_the_canvas(self):
        result = await within(self.effector('processor_image_collage').invoke_async(
            [await self.decoded(self.png(50, 40)), await self.decoded(self.png(30, 30, (0, 255, 0, 255)))],
            {'canvas_pixels': 20000}))
        self.assertIn(result.type_hint, self.raw_hints)
        width, height = self.size_of(result)
        self.assertLessEqual(width * height, 20000)

    async def test_compression_captions_remain_below_tiles_on_repeated_merges(self):
        path = Path(ROOT, 'modules/images/.compress/images.compress.toml')
        with path.open('rb') as stream:
            actions = tomllib.load(stream)['contributions']
        params, = (entry['action']['parameters'] for entry in actions
                   if entry['action']['effector'] == 'processor_image_collage')
        chunks = [await self.decoded(self.png(w, h, color)) for w, h, color in (
            (320, 96, (10, 90, 180, 255)), (96, 256, (200, 80, 10, 255)), (128, 128, (35, 205, 40, 255)))]
        names = ['wide_scene_with_a_long_descriptive_filename.png', 'portrait.png', 'square.png']
        for generation in range(3):
            frames = [self.raw.from_bytes(chunk, await chunk.read_all_async()).frames[0] for chunk in chunks]
            plan = self.lib.plan_collage([self.size_of(chunk) for chunk in chunks], names,
                                         max_pixels=params['canvas_pixels'], shrink=params['shrink_factor'],
                                         caption_pos=params['caption_pos'])
            result = await within(self.effector('processor_image_collage').invoke_async(
                chunks, {**params, 'captions': names}))
            canvas = self.raw.from_bytes(result, await result.read_all_async()).frames[0]
            self.assertLessEqual(canvas.width * canvas.height, params['canvas_pixels'])
            for cell, frame in zip(plan.cells, frames):
                x, y, width, height = cell.image
                self.assertGreaterEqual(cell.caption[1], y + height)
                band = self.lib.crop(canvas, cell.caption)
                self.assertGreater(len(set(band.data[::self.lib.bytes_per_pixel(band.pixel_format)])), 1)
                expected = self.lib.collage([frame], shrink=params['shrink_factor'])
                tile = self.lib.crop(canvas, (x, y, width, height))
                self.assertEqual((tile.width, tile.height), (expected.width, expected.height))
                self.assertEqual(tile.data, expected.data)
            chunks = [result]
            names = [f'collage_{generation + 1}.png']

    async def test_collage_refuses_encoded_input(self):
        with self.assertRaises(Exception):
            await within(self.effector('processor_image_collage').invoke_async([self.png(20, 20)], {}))

    async def test_collage_ages_on_the_next_round(self):
        """Рекурсия сжатия (арх §6 «.compress»): коллаж — обычное сырьё, и фаза 1 следующего круга уменьшает его."""
        collage = await within(self.effector('processor_image_collage').invoke_async(
            [await self.decoded(self.png(200, 160)), await self.decoded(self.png(120, 120, (0, 255, 0, 255)))],
            {'canvas_pixels': 100000}))
        before = self.size_of(collage)
        shrunk = await within(self.effector('processor_image_fit').invoke_async(
            collage, {'factor': 2, 'max_side': 1000, 'max_pixels': 1000000}))
        self.assertNotEqual(shrunk.id, collage.id)
        self.assertLessEqual(self.size_of(shrunk)[0] * 2, before[0] + 1)

    async def test_collage_puts_the_whole_batch_on_one_canvas(self):
        """Решение архитектора 28.10: все картинки пачки — в один коллаж не больше полотна, каждая уменьшена до ячейки."""
        pictures = [await self.decoded(self.png(400, 300)) for _ in range(6)]
        result = await within(self.effector('processor_image_collage').invoke_async(
            pictures, {'canvas_pixels': 120000, 'captions': [''] * 6}))
        width, height = self.size_of(result)
        self.assertLessEqual(width * height, 120000)
        self.assertGreater(width * height, 120000 // 3, 'полотно занято картинками, а не пустотой')

    async def test_collage_of_one_image_still_shrinks(self):
        """Любое слияние уменьшает (решение 28.10): пачка из одной картинки — в shrink_factor раз по стороне."""
        result = await within(self.effector('processor_image_collage').invoke_async(
            [await self.decoded(self.png(400, 300))], {'canvas_pixels': 1000000, 'shrink_factor': 2, 'captions': ['']}))
        self.assertEqual(self.size_of(result), (200, 150))

    def gif(self, count, width=60, height=40):
        """Анимированный gif: `count` кадров разного цвета по 100 мс."""
        frames = [self.lib.make_frame(width, height, 'bgra8', bytes((index * 9 % 256, 40, 200, 255)) * (width * height),
                                      duration_ms=100) for index in range(count)]
        return self.chunk(self.lib.encode_gif(self.lib.build_animation(frames)), 'image/gif', 'gif')

    async def test_storyboard_picks_frames_evenly_first_and_last_always(self):
        processing = __import__('modules.images.effectors.processing', fromlist=['storyboard_picks'])
        self.assertEqual(processing.storyboard_picks(5, 16), [0, 1, 2, 3, 4])
        picks = processing.storyboard_picks(100, 16)
        self.assertEqual((len(picks), picks[0], picks[-1]), (16, 0, 99))
        self.assertEqual(picks, sorted(set(picks)))
        self.assertEqual(processing.storyboard_picks(7, 1), [0])
        self.assertEqual(processing.storyboard_caption('{index}/{total} · {time} s', 3, 40, 300), '4/40 · 0.30 s')

    async def test_storyboard_captions_from_frame_captions(self):
        """Реплики кадров от модуля видео (реестр 120: `frame_captions`) — подпись «время · реплика»; число записей
        не совпало с числом кадров — шаблон по умолчанию."""
        from kernel.entities.meta import AREA_GLOBAL
        processing = __import__('modules.images.effectors.processing', fromlist=['frame_captions'])
        chunk = await self.decoded(self.gif(4))
        chunk.meta.set(AREA_GLOBAL, 'frame_captions', [[0.5, 'Hello'], [12.25, ''], [None, ''], [30.0, '  two   words ']])
        self.assertEqual(processing.frame_captions(chunk, 4),
                         ['0.50 s · Hello', '12.25 s', 'Time unknown', '30.00 s · two words'])
        self.assertIsNone(processing.frame_captions(chunk, 3))
        result = await within(self.effector('processor_image_storyboard').invoke_async(chunk,
                                                                                        {'canvas_pixels': 200000}))
        self.assertEqual(self.raw.frame_count(result), 1)

    async def test_storyboard_of_a_gif_is_one_still_grid_in_the_canvas(self):
        result = await within(self.effector('processor_image_storyboard').invoke_async(
            await self.decoded(self.gif(40)), {'canvas_pixels': 200000}))
        self.assertIn(result.type_hint, self.raw_hints)
        self.assertEqual(self.raw.frame_count(result), 1, 'раскадровка — неподвижное сырьё')
        width, height = self.size_of(result)
        self.assertLessEqual(width * height, 200000)
        self.assertGreater(width * height, 200000 // 3, 'полотно занято кадрами, а не пустотой')

    async def test_storyboard_caps_frames_by_the_setting(self):
        """40 кадров при пределе 4 — сетка 2×2. Кадр 60×40 уже подписи — увеличен вдвое (120×80): два в ряд с
        промежутком."""
        processing = __import__('modules.images.effectors.processing', fromlist=['STORYBOARD_GAP'])
        result = await within(self.effector('processor_image_storyboard').invoke_async(
            await self.decoded(self.gif(40)), {'max_frames': 4, 'canvas_pixels': 1000000}))
        width, height = self.size_of(result)
        self.assertEqual(width, 240 + processing.STORYBOARD_GAP, 'два кадра в ряд')
        self.assertLess(height, width * 2, 'два ряда, а не столбик')

    async def test_storyboard_grid_is_rows_of_frames_in_order(self):
        processing = __import__('modules.images.effectors.processing', fromlist=['storyboard_plan'])
        for count, size in ((16, (400, 300)), (9, (300, 500)), (16, (1920, 1080)), (3, (120, 120))):
            captions = [f'{index + 1}/{count} · 0.00 s' for index in range(count)]
            plan = processing.storyboard_plan([size] * count, captions, 1000000)
            cells = [cell.image[:2] for cell in plan.cells]
            self.assertEqual(cells, sorted(cells, key=lambda point: (point[1], point[0])), (count, size))
            self.assertEqual(len({x for x, _y in cells}), __import__('math').ceil(count ** 0.5), (count, size))

    async def test_storyboard_fits_the_byte_limit(self):
        """Предел — вес сырья сетки, как у доводчика (решение владельца 30.10)."""
        result = await within(self.effector('processor_image_storyboard').invoke_async(
            await self.decoded(self.gif(16, 200, 150)), {'canvas_pixels': 1000000, 'max_bytes': 1200000}))
        width, height = self.size_of(result)
        self.assertLessEqual(width * height * self.lib.bytes_per_pixel(self.raw.info(result)['pixel_format']), 1200000)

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

    async def test_ascii_takes_encoded_raster_in_one_edge(self):
        # Слепой модели: «картинка → текст» — одно ребро, без сырья во весь кадр между декодером и конвертером.
        for hint in ('image/png', 'image/jpeg'):
            route = self.kernel.multimodal.kernel_find_route_non_atomic(hint, 'text/plain')
            self.assertEqual(tuple(route.names), ('converter_image_to_ascii',))
        text = await within(self.effector('converter_image_to_ascii').invoke_async(self.png(40, 20),
                                                                                   {'cols': 10, 'legend': False}))
        self.assertEqual(len(text.text.splitlines()[0]), 10)

    def test_ascii_decodes_big_jpeg_reduced(self):
        from modules.images import ascii, ops
        from modules.images.effectors import processing
        # 4000×3000 на 100 колонок: block3 — растр 300×114, хватит 1/8 (500×375); block5 — 500×190, тоже 1/8.
        self.assertEqual(ops.jpeg_scale(4000, 3000, *ascii.grid(4000, 3000, 100, 'block3')), 8)
        self.assertEqual(ops.jpeg_scale(4000, 3000, *ascii.grid(4000, 3000, 100, 'block5')), 8)
        # Маленькое фото не уменьшается ниже рабочего растра; «авто» берёт растр block3 (вид ещё не известен).
        self.assertEqual(ops.jpeg_scale(640, 480, *ascii.grid(640, 480, 200, 'block3')), 1)
        self.assertEqual(ascii.need(4000, 3000, 100, 'auto'), ascii.grid(4000, 3000, 100, 'block3'))
        jpeg = self.lib.encode_jpeg(self.frame(1600, 1200), quality=80)
        self.assertEqual(processing._ascii_scale(jpeg, 100, 'block3', True), 4)

    def noisy(self, width, height):
        """Подобие фото: плавный перелив с шумом — сотни цветов вразнобой, соседи почти не повторяются."""
        seed, data = 12345, bytearray()
        for y in range(height):
            for x in range(width):
                seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
                noise = (seed >> 16) % 48
                data += bytes(((x * 3 + noise) % 256, (y * 2 + noise) % 256, (x + y + noise) % 256, 255))
        return self.lib.make_frame(width, height, 'bgra8', bytes(data))

    def test_ascii_auto_tells_photo_from_synthetic(self):
        from modules.images import ascii, render
        chart = render.chart({'series': [{'name': 'A', 'values': [3, 5, 2, 8]}], 'width_px': 400, 'height_px': 250})
        chart = chart.frames[0] if hasattr(chart, 'frames') else chart
        photo = self.noisy(200, 150)
        self.assertEqual(ascii.classify(chart, 0.5, 0.5), ascii.SYNTHETIC)
        self.assertEqual(ascii.classify(photo, 0.5, 0.5), ascii.PHOTO)
        # После jpeg график остаётся синтетикой (число цветов растёт, концентрация — нет).
        again = self.lib.decode(self.lib.encode_jpeg(chart, quality=80)).frames[0]
        self.assertEqual(ascii.classify(again, 0.5, 0.5), ascii.SYNTHETIC)

    async def test_ascii_for_the_model_carries_a_legend(self):
        text = (await within(self.effector('converter_image_to_ascii').invoke_async(self.png(40, 20), {'cols': 10}))).text
        first, fence = text.split('\n')[:2]
        self.assertIn('ASCII art made automatically', first)
        self.assertEqual(fence, '```text')
        self.assertTrue(text.endswith('```'))
        bare = await within(self.effector('converter_image_to_ascii').invoke_async(
            self.png(40, 20), {'cols': 10, 'mode': 'brightness', 'legend': False}))
        self.assertEqual(len(bare.text.splitlines()[0]), 10)

    async def test_chart_generator(self):
        made = await within(self.effector('generator_image_chart').invoke_async(
            {'series': [{'name': 'A', 'values': [1, 2, 3]}], 'width_px': 200, 'height_px': 100}))
        self.assertEqual(self.raw.info(made)['width_px'], 200)
