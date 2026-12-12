# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Finished pixels, camera bounds and their connection to the public render tools."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from kernel.serialization.structural.detached_chunk import DetachedBinaryChunk


class PixelFeedbackTests(unittest.TestCase):
    def test_native_viewport_keeps_suspicious_readback_and_refuses_a_lost_device(self):
        from modules.graphics3d.lib import micro3d
        from modules.graphics3d.lib.micro3d.core.errors import GpuLostError, GpuReadbackWarning
        from modules.graphics3d.lib.micro3d.render import native

        scene = micro3d.Scene()
        scene.add_box(name='subject')
        device = SimpleNamespace(software=False, close=Mock())
        engine = native.FastNativeAcceleratedRenderer(scanline_fallback=False)

        def flat_readback(_device, framebuffer, *_args):
            framebuffer.clear(0.25, 0.25, 0.25, 1)

        with patch.object(native, 'gpu_open', return_value=device), patch.object(native, '_draw', side_effect=flat_readback), \
                patch.object(engine, '_scanline', side_effect=AssertionError('unexpected scanline')):
            with self.assertWarnsRegex(GpuReadbackWarning, 'uniform readback'):
                frame = engine.render(scene, width=64, height=48, mode=micro3d.RenderMode('shaded'))
            self.assertEqual('native', frame.render_engine)
            device.close.assert_called_once()

        with patch.object(native, 'gpu_open', side_effect=GpuLostError('lost device')), \
                patch.object(engine, '_scanline', side_effect=AssertionError('unexpected scanline')):
            with self.assertRaisesRegex(GpuLostError, 'lost device'):
                engine.render(scene, width=64, height=48)

    def test_exposure_warning_uses_surface_samples_and_inclusive_stops(self):
        from modules.graphics3d.effectors.frame_feedback import exposure_warning
        from modules.graphics3d.schema import FrameWarningSettings

        def note(value, hits=64):
            frame = {'beauty.surface': SimpleNamespace(width=8, height=8, data=[value] * 192),
                     'coverage.surface': SimpleNamespace(data=[1] * hits + [0] * (64 - hits))}
            return exposure_warning(frame, ('view', 'top'), FrameWarningSettings())

        self.assertIn('too dark', note(0.18 / 65536))
        self.assertIn('too bright', note(0.18 * 65536))
        self.assertEqual('', note(0.18 * 65535))
        self.assertEqual('', note(0.18 / 65536, 1))
        self.assertIn('No measurable HDR light', note(0))
        self.assertEqual('', note(0, 0))

    def test_display_diagnostics_refuse_before_reading_pixels(self):
        from modules.graphics3d.effectors.frame_feedback import frame_feedback
        from modules.graphics3d.lib.micro3d.core.errors import EffortExhaustedError, MemoryExceededError
        from modules.graphics3d.lib.micro3d.core.limits import Homeostasis, Limits

        class Unreadable:
            def __getitem__(self, _):
                raise AssertionError('diagnostic read pixels after budget exhaustion')

        tile = SimpleNamespace(width=512, height=512)
        for markup in (False, True):
            for serotonin, cortisol, error in ((1, 100000, EffortExhaustedError),
                                               (10000, 128, MemoryExceededError)):
                with self.subTest(markup=markup, error=error):
                    budget = Homeostasis(Limits(serotonin=serotonin, cortisol=cortisol))
                    with self.assertRaises(error):
                        frame_feedback(None, Unreadable(), tile, [{'color': tile}], [('view', 'top')],
                                       dict(color_samples='always', markup=markup, engine=''), budget=budget)
                    self.assertEqual(budget.live_bytes, 0)

    def test_strata_and_swatches(self):
        from modules.graphics3d.effectors.frame_feedback import observation, positions, swatches
        for width, height in ((3, 5), (1701, 481), (1, 75000), (100003, 1)):
            samples = list(positions(width, height))
            self.assertEqual(len(set(samples)), len(samples))
            self.assertLessEqual(len(samples), 64000)
            self.assertEqual(samples, list(positions(width, height)))
        self.assertIn('transparent', swatches(lambda x,y: (255,0,0,0), 2, 1)[0])
        self.assertEqual(swatches(lambda x,y: (255,0,0,128) if x else (0,255,255,0), 2, 1),
                         ['#FF000040  #FF000040  #FF000040']*3)
        for gray, note in ((255, 'very bright'), (0, 'very dark'), (120, 'same colour')):
            self.assertIn(note, observation(lambda x,y: (gray,gray,gray,255), 20, 20))
        self.assertIn('No visible', observation(lambda x,y: (255,255,255,0), 20, 20))
        # Equiluminant colours trigger the luma warning, while remaining distinct in RGB.
        self.assertIn('low luminance contrast', observation(lambda x,y: (255,0,0,255) if x%2 else (0,75,0,255), 300, 311))

    def test_contrast_boundary_and_settings(self):
        from modules.graphics3d.effectors.frame_feedback import observation
        from modules.graphics3d.schema import FrameWarningSettings

        def note(span, **options):
            def pixel(x, y):
                value = 180 + (x % 2) * span
                return value, value, value, 255
            return observation(pixel, 10, 10, FrameWarningSettings(**options))

        self.assertIn('low luminance contrast', note(32))
        self.assertEqual('', note(33))
        self.assertEqual('', note(29, contrast_span=28))
        self.assertIn('very bright', note(32, bright_luma=180))

    def test_format_series_engine_and_channel_order(self):
        from modules.graphics3d.effectors.frame_feedback import frame_feedback, FEEDBACK_KEY
        from modules.graphics3d.lib.micro3d.core.limits import Homeostasis
        class Frame(dict):
            pass
        tile = SimpleNamespace(width=12,height=12)
        frame = Frame(color=tile)
        def notes(mode, markup, engine, path, color, series=False, bgra=False):
            frame.render_engine = path
            chunk = DetachedBinaryChunk(b'x', type_hint='image/png', extension='png')
            frame_feedback(chunk, bytes(color)*144, tile, [frame], [('view','top')],
                           dict(color_samples=mode,markup=markup,engine=engine), budget=Homeostasis(), series=series, bgra=bgra)
            return '\n'.join(chunk.meta.find_visible(FEEDBACK_KEY)[1] or ())
        white = [255]*4
        for mode in ('auto','always','off'):
            for engine,markup in (('',True),('WORKBENCH',False)):
                result = notes(mode,markup,engine,'native',white)
                self.assertEqual('Color samples' in result,mode=='always')
                self.assertNotIn('very bright',result)
            for path in ('native','native_software','projection','pathtrace'):
                result = notes(mode,False,'',path,white,True)
                self.assertIn('very bright',result)
                self.assertEqual('hardware=false' in result,path=='native')
                self.assertEqual('Color samples' in result,mode!='off')
        self.assertEqual(notes('always',True,'','native',(1,2,3,200)),
                         notes('always',True,'','projection',(3,2,1,200),bgra=True))

    def test_collage_excludes_captions_and_attributes_each_tile(self):
        from modules.graphics3d.effectors.frame_feedback import FEEDBACK_KEY, frame_feedback
        from modules.graphics3d.lib.micro3d.core.limits import Homeostasis

        class Frame(dict):
            pass

        side, line = 20, 6
        picture = SimpleNamespace(width=2*side, height=2*(side+line))
        data = bytearray(b'\xff\xff\xff\xff' * (picture.width * picture.height))
        frames = []
        for index, engine in enumerate(('projection', 'native', 'native_software')):
            tile = Frame(color=SimpleNamespace(width=side, height=side))
            tile.render_engine = engine
            frames.append(tile)
            for y in range(side):
                for x in range(side):
                    pos = ((index // 2 * (side + line) + line + y) * picture.width + index % 2 * side + x)*4
                    colour = ((25, 30, 55) if y < side // 2 else (44, 99, 40)) if index == 0 else (255,) * 3
                    data[pos:pos+4] = bytes((*colour, 255))
        chunk = DetachedBinaryChunk(b'x', type_hint='image/png', extension='png')
        shots = [('view', name) for name in ('top', 'left', 'front')]
        frame_feedback(chunk, data, picture, frames, shots, dict(color_samples='auto', markup=False, engine=''),
                       budget=Homeostasis())
        lines = chunk.meta.find_visible(FEEDBACK_KEY)[1]
        self.assertNotIn('top', lines)
        self.assertIn('left', lines)
        self.assertIn('front', lines)
        self.assertEqual(sum('hardware=false' in line for line in lines), 1)
        self.assertEqual(sum('Color samples' in line for line in lines), 2)
