# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Float-сырьё картинок (канон v26.170, решение владельца 03.11): `image/gray32f`, `image/bgra32f`.

Круг «float → 8 бит → float» (`normalize` — диапазон значений кадра → 0…1, `clamp` — 0…1 как есть; NaN и ±∞ не роняют
перевод), цветность float ↔ float, обработчики `apply` / `fit` оставляют float float, анализаторы токенов и
показателей, `image.is_raw`, мета `images.raw`, маршрут float-сырья к кодировщику png.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import array
import importlib
import sys

from kernel.rules import CheckContext
from tests._support.waiting import within
from tests.stand.images._support import MODULE, ImagesStandCase

#: Шаг 8 бит: ошибка круга «float → 8 бит → float» — не больше половины шага (округление до ближайшего).
HALF_STEP = 0.5 / 255 + 1e-6


def floats(data):
    values = array.array('f')
    values.frombytes(bytes(data))
    if sys.byteorder != 'little':
        values.byteswap()
    return list(values)


def packed(values):
    out = array.array('f', values)
    if sys.byteorder != 'little':
        out.byteswap()
    return out.tobytes()


class FloatRawStand(ImagesStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.ops = importlib.import_module(f'modules.{MODULE}.ops')

    def float_chunk(self, fmt, width, height, values):
        frame = self.lib.make_frame(width, height, fmt, packed(values))
        detached = self.raw.to_chunk(frame, keep_float=True)
        self.assertEqual(detached.type_hint, f'image/{fmt}')
        return self.kernel.multimodal.make_binary_chunk(detached, self.effector('processor_image_apply').owner)

    async def pixels(self, chunk):
        image = self.raw.from_bytes(chunk, bytes(await chunk.read_all_async()))
        return image.frames[0]

    async def test_float_to_8_bit_and_back_round_trip(self):
        """Круг: float (произвольный диапазон) → 8 бит `normalize` эффектором → float (0…1); значения — растянутые на
        0…1 исходные с ошибкой не больше половины шага 8 бит."""
        source = [-3.0 + 0.37 * index for index in range(12)]
        chunk = self.float_chunk('gray32f', 4, 3, source)
        eight = await within(self.effector('converter_image_depth').invoke_async(chunk))
        self.assertEqual(eight.type_hint, 'image/gray8')
        self.assertEqual(self.raw.info(eight)['pixel_format'], 'gray8')
        frame = await self.pixels(eight)
        self.assertEqual((frame.data[0], frame.data[-1]), (0, 255), 'normalize: минимум кадра → 0, максимум → 255')
        back = floats(self.ops.depth(frame, 'gray32f').frames[0].data)
        low, high = min(source), max(source)
        for got, want in zip(back, source):
            self.assertAlmostEqual(got, (want - low) / (high - low), delta=HALF_STEP)

    async def test_extra_depth_converter_takes_the_other_pairs(self):
        """Решение владельца 04.11: float → 16 бит и целые → float — немаршрутизируемым `converter_image_depth_extra`
        (у маршрутизируемого у входа один выход — гейт ядра); круг 8 бит → float → 16 бит."""
        extra = self.effector('converter_image_depth_extra')
        self.assertFalse(extra.routable)
        source = [0.0, 0.25, 0.5, 1.0]
        chunk = self.float_chunk('gray32f', 2, 2, source)
        sixteen = await within(extra.invoke_async(chunk, {'mapping': 'clamp'}))
        self.assertEqual(sixteen.type_hint, 'image/gray16')
        eight = await within(self.effector('converter_image_depth').invoke_async(chunk, {'mapping': 'clamp'}))
        back = await within(extra.invoke_async(eight))
        self.assertEqual(back.type_hint, 'image/gray32f')
        for got, want in zip(floats((await self.pixels(back)).data), source):
            self.assertAlmostEqual(got, want, delta=HALF_STEP)

    async def test_clamp_keeps_unit_values_and_survives_nan_and_infinity(self):
        unit = [0.0, 0.25, 0.5, 1.0, -1.0, 2.0, float('nan'), float('inf')]
        chunk = self.float_chunk('gray32f', 4, 2, unit)
        eight = await within(self.effector('converter_image_depth').invoke_async(chunk, {'mapping': 'clamp'}))
        self.assertEqual(list((await self.pixels(eight)).data), [0, 64, 128, 255, 0, 255, 0, 255])
        back = floats(self.ops.depth(await self.pixels(eight), 'gray32f').frames[0].data)
        for got, want in zip(back[:4], unit[:4]):
            self.assertAlmostEqual(got, want, delta=HALF_STEP)
        normalized = await within(self.effector('converter_image_depth').invoke_async(chunk))
        data = (await self.pixels(normalized)).data
        self.assertEqual((data[4], data[5], data[6], data[7]), (0, 255, 0, 255), 'вне конечных — края, NaN — 0')
        with self.assertRaises(ValueError):
            self.ops.depth(await self.pixels(chunk), 'gray8', 'stretch')

    async def test_color_float_keeps_alpha_and_round_trips_through_16_bit(self):
        pixel = [10.0, 20.0, 30.0, 0.5]
        values = pixel + [v * 2 if index < 3 else v for index, v in enumerate(pixel)]
        chunk = self.float_chunk('bgra32f', 2, 1, values)
        eight = await within(self.effector('converter_image_depth').invoke_async(chunk))
        self.assertEqual(eight.type_hint, 'image/bgra8')
        data = (await self.pixels(eight)).data
        self.assertEqual((data[0], data[6]), (0, 255), 'один диапазон на все каналы цвета кадра')
        self.assertEqual((data[3], data[7]), (128, 128), 'прозрачность не растягивается — 0…1 как есть')
        image = self.lib.make_frame(2, 1, 'bgra32f', packed(values))
        sixteen = self.ops.depth(image, 'bgra16')
        self.assertEqual(sixteen.frames[0].meta.pixel_format, 'bgra16')
        back = floats(self.ops.depth(sixteen, 'bgra32f').frames[0].data)
        self.assertAlmostEqual(back[0], 0.0, delta=1e-4)
        self.assertAlmostEqual(back[6], 1.0, delta=1e-4)

    async def test_colorspace_float_to_float(self):
        chunk = self.float_chunk('bgra32f', 2, 2, [0.5, 0.5, 0.5, 1.0] * 4)
        gray = await within(self.effector('converter_image_colorspace').invoke_async(chunk))
        self.assertEqual(gray.type_hint, 'image/gray32f')
        self.assertAlmostEqual(floats((await self.pixels(gray)).data)[0], 0.5, delta=1e-3)
        color = await within(self.effector('converter_image_colorspace').invoke_async(gray))
        self.assertEqual(color.type_hint, 'image/bgra32f')

    async def test_apply_and_fit_keep_float(self):
        chunk = self.float_chunk('gray32f', 8, 6, [7.5] * 48)
        rotated = await within(self.effector('processor_image_apply').invoke_async(
            chunk, {'steps': [{'op': 'rotate', 'angle_deg': 90}, {'op': 'flip'}]}))
        self.assertEqual(rotated.type_hint, 'image/gray32f')
        frame = await self.pixels(rotated)
        self.assertEqual((frame.meta.width, frame.meta.height), (6, 8))
        self.assertAlmostEqual(floats(frame.data)[0], 7.5, delta=1e-5, msg='float вне 0…1 — как есть')
        fitted = await within(self.effector('processor_image_fit').invoke_async(chunk, {'max_side': 4}))
        self.assertEqual(fitted.type_hint, 'image/gray32f')
        self.assertEqual(self.raw.info(fitted)['width_px'], 4)
        same = await within(self.effector('processor_image_fit').invoke_async(chunk, {'max_side': 100}))
        self.assertEqual(same.id, chunk.id, 'в пределах — входной чанк как есть')

    async def test_tokens_measures_meta_and_is_raw(self):
        chunk = self.float_chunk('bgra32f', 40, 30, [0.0, 0.0, 0.0, 1.0] * 1200)
        for fmt in ('gray32f', 'bgra32f'):
            self.assertIsNotNone(self.effector(f'get_image_{fmt}_tokens'), fmt)
        ok, tokens = self.effector('get_image_bgra32f_tokens').try_invoke(chunk)
        self.assertTrue(ok)
        self.assertGreater(tokens['value'], 0)
        ok, width = self.effector('analyzer_image_width').try_invoke(chunk)
        self.assertEqual((ok, width['value']), (True, 40))
        meta = self.raw.info(chunk)
        self.assertEqual((meta['pixel_format'], meta['width_px'], meta['height_px']), ('bgra32f', 40, 30))
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic({'assert': 'image.is_raw'}, format='structure',
                                                                        strict=True)
        self.assertIs(tree.check(chunk, CheckContext(reason_depth=-1, language='en')), True)

    async def test_router_takes_float_to_png_through_8_bit(self):
        """Кодировщики float не едят: маршрут к png — через 8 бит (`normalize` по умолчанию), цепочка исполняется."""
        route = self.kernel.multimodal.kernel_find_route_non_atomic('image/bgra32f', 'image/png')
        self.assertEqual(tuple(route.names), ('converter_image_depth', 'encoder_image_png'))
        chunk = self.float_chunk('bgra32f', 3, 2, [1.0, 2.0, 3.0, 1.0] * 6)
        png = await within(self.kernel.multimodal.kernel_build_chain_atomic(route.names).run_async(chunk))
        self.assertEqual(png.type_hint, 'image/png')
        decoded = self.lib.decode(bytes(await png.read_all_async())).frames[0]
        self.assertEqual((decoded.meta.width, decoded.meta.height), (3, 2))
