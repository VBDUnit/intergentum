# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Scope arithmetic and integration through the real image, shell and Python doors."""

import importlib
import os
import struct
import unittest

from tests.stand.images._support import ImagesStandCase
from tests.stand.images.test_commands import ImagesCommandsStandCase
from tests.stand.images.test_doors import jpeg_turned
from tests.stand.typhon_heavy._support import HAS_IMAGES, HeavyStandCase

TOOLS = (
    'image_color_diagnostics', 'image_vectorscope', 'image_waveform_brightness_saturation',
    'image_waveform_rgb', 'image_waveform_yuv', 'image_histogram',
)
PNG_SIG = b'\x89PNG\r\n\x1a\n'
SCOPES = ('card-rgb', 'card-yuv', 'vectorscope', 'brightness-saturation-parade', 'rgb-parade',
          'yuv-overlay', 'histogram-rgb-overlay')


def two_frames(mi):
    black = mi.make_frame(3, 2, 'gray8', b'\0' * 6, duration_ms=200)
    white = mi.make_frame(3, 2, 'gray8', b'\xff' * 6, duration_ms=200)
    return mi.build_animation([black, white])


class ColorScopeMathTest(ImagesStandCase):
    async def test_projection_of_reference_colors_and_spatial_waveform(self):
        core = importlib.import_module(self.lib.__name__ + '._colorscope')
        project = core._projector(True, True)
        cases = [
            ((0, 0, 0), (0, 0, 128, 128)),
            ((128, 128, 128), (128, 0, 128, 128)),
            ((255, 255, 255), (255, 0, 128, 128)),
            ((255, 0, 0), (76, 255, 85, 255)),
            ((0, 255, 0), (150, 255, 44, 21)),
            ((0, 0, 255), (29, 255, 255, 107)),
            ((0, 255, 255), (179, 255, 171, 1)),
            ((255, 0, 255), (105, 255, 212, 235)),
            ((255, 255, 0), (226, 255, 1, 149)),
        ]
        raster = self.lib.make_frame(len(cases), 1, 'bgr8',
                                     bytes(component for rgb, _ in cases for component in reversed(rgb)))
        org = self.lib.Homeostasis(self.lib.DEFAULT)
        panels = core._panels('card-yuv', None, None, None)
        with org.scope():
            projection, count = core._accumulate(raster, self.lib.Rect(0, 0, len(cases), 1),
                                                  None, len(cases), panels, org)
            self.assertEqual(count, len(cases))
            self.assertEqual(sum(projection.vector), count)
            gray = self.lib.convert(raster, 'gray8').data
            for column, ((r, g, b), (y, s, cb, cr)) in enumerate(cases):
                with self.subTest(rgb=(r, g, b)):
                    self.assertEqual(project(b, g, r), (y, r, g, b, s, cb, cr))
                    self.assertEqual(gray[column], y)
                    self.assertEqual(projection.waves[core.Y][y * len(cases) + column], 1)
                    self.assertEqual(projection.waves[core.S][s * len(cases) + column], 1)
                    self.assertEqual(projection.vector[cr * 256 + cb], 3 if (cb, cr) == (128, 128) else 1)
        self.assertEqual(org.cortisol, 0)

    async def test_fixed_depth_alpha_empty_region_and_exact_roi(self):
        gray16 = self.lib.make_frame(3, 1, 'gray16', struct.pack('<3H', 0, 257 * 128, 65535))
        stats = self.lib.color_scope(gray16, 'histogram-brightness').stats
        self.assertEqual((stats['source_format'], stats['analyzed_format']), ('gray16', 'gray8'))
        self.assertEqual(stats['levels']['Y']['at_255'], 1)
        pixels = (1, 1, 1, 0, .25, .5, float('nan'), .5, -1, float('inf'), 2, 1)
        color = self.lib.make_frame(3, 1, 'bgra32f', struct.pack('<12f', *pixels))
        measured = self.lib.color_scope(color, 'histogram-r', rect='2x1+1+0', sampling='full')
        self.assertEqual((measured.stats['positions'], measured.stats['pixels']), (2, 2))
        r = measured.stats['levels']['R']
        self.assertEqual((r['min'], r['max'], r['at_0_pct'], r['at_255_pct']), (0, 255, 50, 50))
        self.assertEqual(measured.stats['levels']['B']['max'], 64)
        empty = self.lib.color_scope(color, 'vectorscope', rect=(0, 0, 1, 1))
        self.assertEqual(empty.stats['pixels'], 0)
        self.assertIsNone(empty.stats['levels']['R']['min'])
        self.assertIn('No measurable pixels', empty.text)

    async def test_sampling_avoids_parity_bias_and_full_roi_finds_one_pixel(self):
        w, h = 2000, 1000
        row_white = b'\x00\xff' * (w // 2)
        row_black = b'\0' * w
        striped = self.lib.make_frame(w, h, 'gray8', (row_white + row_black) * (h // 2))
        first = self.lib.color_scope(striped, 'histogram-brightness', width=320, height=256)
        second = self.lib.color_scope(striped, 'histogram-brightness', width=320, height=256)
        self.assertEqual(first, second)
        self.assertEqual(first.stats['sampling'], 'sampled')
        self.assertEqual(first.stats['positions'], 500_000)
        self.assertAlmostEqual(first.stats['levels']['Y']['at_255_pct'], 25, delta=0.2)
        pattern = bytearray(w * h)
        pattern[511 * w + 763] = 255
        defect = self.lib.make_frame(w, h, 'gray8', pattern)
        roi = self.lib.color_scope(defect, 'histogram-brightness', rect='5x3+761+510', sampling='full')
        self.assertEqual(roi.stats['levels']['Y']['at_255'], 1)
        for width, height in ((1, 500_003), (500_003, 1)):
            thin = self.lib.make_frame(width, height, 'gray8', b'\xff' * 500_003)
            self.assertEqual(self.lib.color_scope(thin, 'histogram-g').stats['positions'], 500_000)

    async def test_all_presets_and_ring_and_shared_budgets(self):
        image = self.frame(16, 4, (34, 201, 87, 255))
        base = self.lib.color_scope(image).stats
        for family in self.lib.COLOR_SCOPE_PRESETS:
            for preset in self.lib.COLOR_SCOPE_PRESETS[family]:
                with self.subTest(preset=preset):
                    out = self.lib.color_scope(image, preset)
                    self.assertEqual(out.stats, base)
                    self.assertEqual(out.frame.pixel_format, 'bgr8')
        on = self.lib.color_scope(image, 'vectorscope')
        off = self.lib.color_scope(image, 'vectorscope', scales=False)
        self.assertEqual(on.stats, off.stats)
        render = importlib.import_module(self.lib.__name__ + '._scope_render')
        color = bytes(reversed(render._RING))
        self.assertIn(color, on.frame.data)
        self.assertNotIn(color, off.frame.data)
        other_card = self.lib.color_scope(image, 'card-yuv', tone_layout='parade', channel_layout='parade',
                                          histogram_layout='rgb-overlay', captions=False)
        self.assertEqual(other_card.stats, base)
        life = self.lib.Homeostasis(self.lib.Limits(max_output_bytes=3_000_000))
        life.charge(100)
        with self.assertRaises(self.lib.CortisolOverflow):
            self.lib.color_scope(image, homeostasis=life)
        self.assertEqual(life.cortisol, 100)
        self.assertGreater(life.cortisol_peak, 100)
        life = self.lib.Homeostasis(self.lib.Limits(step_budget=1000))
        with self.assertRaises(self.lib.Burnout):
            self.lib.color_scope(image, homeostasis=life)
        self.assertEqual(life.cortisol, 0)
        for options in ({'rect': '0x1+0+0'}, {'rect': '1x1+16+0'}, {'frame': 1}, {'width': 100},
                        {'sampling': 'auto'}, {'preset': 'vectorscope', 'tone_layout': 'parade'}):
            with self.subTest(options=options):
                with self.assertRaises(self.lib.ImageError):
                    self.lib.color_scope(image, **options)


class ColorScopeToolTest(ImagesStandCase):
    async def test_flat_tools_return_one_png_and_the_same_numeric_report(self):
        image = self.png(6, 4, (255, 128, 0, 255))
        for tool, preset in zip((TOOLS[0], *TOOLS), SCOPES, strict=True):
            with self.subTest(tool=tool, preset=preset):
                answer = await self.answer(tool, image=(image,), preset=preset, rect='3x2+1+1', sampling='full')
                self.assertEqual(len(answer), 2, [getattr(chunk, 'text', chunk) for chunk in answer])
                report, picture = answer
                self.assertIn('region 3×2+1+1', report.text)
                self.assertIn('Measured 6 pixels.', report.text)
                self.assertIn('R  255…255 · 0: 0% (0) · 255: 100% (6)', report.text)
                self.assertEqual(picture.type_hint, 'image/png')
                self.assertEqual((await picture.read_all_async())[:8], PNG_SIG)
                self.assertEqual(report.text, self.lib.color_scope(await self.image_of(image), preset,
                                                                   rect='3x2+1+1', sampling='full').text)

    async def test_animation_and_raw_and_stored_jpeg(self):
        image = two_frames(self.lib)
        for encode in (self.lib.encode_gif, self.lib.encode_png):
            chunk = self.chunk(encode(image), 'application/octet-stream')
            report, _ = await self.answer('image_histogram', image=(chunk,), frame='1')
            self.assertIn('Frame 1', report.text)
            self.assertIn('Y  255…255', report.text)
        jpeg = self.chunk(jpeg_turned(self.lib, 8, 6, 6), 'image/jpeg', 'jpg')
        report, _ = await self.answer('image_histogram', image=(jpeg,), rect='2x3+6+2')
        self.assertIn('region 2×3+6+2', report.text)
        raw = self.raw.to_chunk(self.lib.make_frame(2, 2, 'gray32f', struct.pack('<4f', .25, .5, .25, .5)),
                                keep_float=True)
        attached = self.kernel.multimodal.make_binary_chunk(raw, self.effector('converter_image_color_scope').owner)
        report, _ = await self.answer('image_histogram', image=(attached,))
        self.assertIn('gray32f → gray8', report.text)
        self.assertIn('Y  64…128', report.text)


class ColorScopeShellTest(ImagesCommandsStandCase):
    async def test_presets_frame_help_and_write_rights(self):
        apng = self.lib.encode_png(two_frames(self.lib))
        self.put('anim.png', apng)
        self.put('anim.gif', self.lib.encode_gif(two_frames(self.lib)))
        args = f'{self.work}/anim.png {self.work}/scope.png --frame 1 --rect 2x1+1+1 --no-scales'
        for preset in SCOPES:
            text = self.text_of(await self.call(f'image-scopes {preset} {args}', 'image-scopes', paths=f'{self.work} rw'))
            self.assertIn('[exit code: 0]', text)
            self.assertIn('region 2×1+1+1', text)
            self.assertIn('Y  255…255', text)
            self.assertEqual(self.read('scope.png')[:8], PNG_SIG)
        gif = self.text_of(await self.call('image-scopes histogram-brightness ' + args.replace('anim.png', 'anim.gif'),
                                           'image-scopes', paths=f'{self.work} rw'))
        self.assertIn('Y  255…255', gif)
        expected = self.lib.color_scope(two_frames(self.lib), 'histogram-brightness',
                                       frame=1, rect='2x1+1+1', scales=False).frame
        actual = self.lib.decode(self.read('scope.png')).frames[0]
        self.assertEqual(self.lib.convert(actual, 'bgr8').data, expected.data)
        help_text = self.text_of(await self.call('image-scopes --help', 'image-scopes'))
        self.assertIn('histogram-brightness-rgb', help_text)
        blocked = self.text_of(await self.call(f'image-scopes card-rgb {args}', 'image-scopes', paths=f'{self.work} r'))
        self.assertNotIn('[exit code: 0]', blocked)
        self.assertEqual(self.read('anim.png'), apng)


@unittest.skipUnless(HAS_IMAGES, 'модуля изображений нет')
class ColorScopeFacadeTest(HeavyStandCase):
    async def test_readings_and_frame_selection_and_png_output(self):
        await self.catalog_ready()
        mi = importlib.import_module('modules.images.lib.microimg')
        self.put('anim.png', mi.encode_png(two_frames(mi)))
        self.put('anim.gif', mi.encode_gif(two_frames(mi)))
        self.put('jpeg.jpg', jpeg_turned(mi, 8, 6, 6))
        for kind in ('png', 'gif'):
            script = f"""
from PIL import Image
with Image.open("{self.work}/anim.{kind}") as im:
    im.seek(1)
    for preset in {list(SCOPES)!r}:
        scope, readings = im.color_scope(preset, frame=1, rect="2x1+1+1", sampling="full")
        print(readings["frame"], readings["positions"], readings["levels"]["Y"]["at_255"])
        scope.save("{self.work}/scope.png")
        scope.close()
    scope, readings = im.color_scope("histogram-r")
    print("first", readings["frame"], readings["levels"]["Y"]["at_0"])
with Image.open("{self.work}/jpeg.jpg") as rot:
    scope, readings = rot.color_scope("histogram-r", rect="2x2+0+6")
    print(readings["rect"])
"""
            messages, answer = await self.call(script=script, packages='Pillow', paths=f'{self.work} rw')
            text = self.local_text(messages)
            self.assertEqual(text.count('1 2 2'), len(SCOPES), text)
            self.assertIn('first 0 6', text)
            self.assertIn('[0, 6, 2, 2]', text)
            self.assertEqual(self.read('scope.png')[:8], PNG_SIG)
            expected = mi.color_scope(two_frames(mi), SCOPES[-1], frame=1, rect='2x1+1+1').frame
            actual = mi.decode(self.read('scope.png')).frames[0]
            self.assertEqual(mi.convert(actual, 'bgr8').data, expected.data)
