# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""All stock facade providers in the same catalog and execution environment."""
import importlib
from io import BytesIO
import os
import shutil
import tempfile
from zipfile import ZipFile

from kernel.entities.chunks import BinaryChunk
from kernel.launch_config import LaunchConfiguration
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.typhon_heavy._snapshots import SnapshotChecks
from tests.stand.typhon_heavy._support import HeavyStandCase


class PackageCompatibility(SnapshotChecks, HeavyStandCase):
    names = ('archives', 'documents', 'graphics3d', 'images', 'video_audio', 'typhon_heavy')

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = folder.name
        for name in cls.names:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(cls.folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))

    async def asyncSetUp(self):
        await super(HeavyStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('settings-')))
        load_modules(self.kernel, self.folder, {n: {'critical': n == 'typhon_heavy'} for n in self.names})
        self.room_id, self.root = self.room(self.kernel)
        self.module_state = importlib.import_module('modules.typhon_heavy.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def test_result_types_in_one_program(self):
        from modules.images.lib import microimg
        from modules.graphics3d.lib import micro3d
        script = '''from openpyxl import Workbook
from PIL import Image, ImageSequence, ImageDraw
import bpy
wb = Workbook()
wb.active["B7"] = 125
a = Image.new("RGB", (2,2), "red")
b = Image.new("RGB", (2,2), "blue")
im = ImageSequence.build([a, b], duration=100, loop=3)
im.seek(1)
ImageDraw.Draw(im).rectangle((0,0,1,1), fill="green")
s = bpy.context.scene
s.render.engine = "BLENDER_WORKBENCH"
s.render.resolution_x = 48
s.render.resolution_y = 32
s.render.resolution_percentage = 100
bpy.ops.render.render()
rr = bpy.data.images["Render Result"]
publish_result(wb, im, s, rr, sep="", end="")
assert im.tell() == 1
"done"'''
        for order in ['Documents; Pillow; ThreeD', 'ThreeD; Pillow; Documents']:
            with self.subTest(order=order):
                chunks = await self.snapshots(order, script)
                self.assertEqual([x.extension for x in chunks], ['xlsx', 'png', 'm3d', 'png'])
                self.assertEqual(chunks[1].type_hint, 'image/apng')
                with ZipFile(BytesIO(self.payload(chunks[0]))) as book:
                    self.assertIn(b'125', book.read('xl/worksheets/sheet1.xml'))
                animation = microimg.decode(self.payload(chunks[1]))
                self.assertEqual(len(animation.frames), 2)
                self.assertEqual(animation.frames[1].data[:3], b'\x00\x80\x00')
                scene = micro3d.decode_m3d(self.payload(chunks[2])).scene
                self.assertTrue(list(scene.iter_nodes()))
                render = micro3d.decode_image(self.payload(chunks[3]))
                self.assertEqual((render.width, render.height), (48, 32))
                self.assertFalse(self.result.files_touched['written'])

    async def test_cad_refusal_keeps_the_reason(self):
        await self.catalog_ready()
        script = '''import cadquery as cq
p = cq.Workplane("XY").box(1,2,3)
face = p.faces(">Z").val()
publish_result(face, end="")
'''
        for ending in ('exit(face)', 'face', '[face]'):
            messages, answer = await self.call(script=script + ending, packages='ThreeD')
            refusal, = [c.text for m in messages if self.meta_of(m, 'forward_group') for c in m.chunks]
            explanation = refusal.split('): ', 1)[1][:-1]
            self.assertTrue(explanation)
            self.assertIn(explanation, self.text_of(answer))
            self.assertFalse(self.script_output(answer, 'value'))

    async def test_arrays_from_two_providers(self):
        for order in ['Matplotlib; OpenCV', 'OpenCV; Matplotlib']:
            chunks = await self.snapshots(order, '''import cv2
fig, axes = plt.subplots(2, 2, figsize=(1, 1))
pixels = cv2.imdecode(PNG)
publish_result(axes, pixels, sep="", end="")
"done"'''.replace('PNG', self._png()))
            self.assertNotIsInstance(chunks[0], BinaryChunk)
            self.assertEqual(chunks[1].type_hint, 'image/png')

    def _png(self):
        from modules.video_audio.lib import microimg
        return repr(microimg.encode_png(microimg.make_frame(2, 2, 'bgr8', bytes(12))))

    async def test_self_description(self):
        catalog = await self.catalog_ready()
        for package, group in [('Archives', 'members'), ('Documents', 'xlsx_more'), ('Codes', 'styles'),
                               ('Matplotlib', 'artists'), ('OpenCV', 'imageops'),
                               ('Pydub', 'edit'), ('PyAV', 'frames')]:
            with self.subTest(package=package):
                self.assertIn('publish_result(', catalog.find(package).description)
                for args in ({}, {'section': group}):
                    _, answer = await self.call('describe_package', package=package, **args)
                    self.assertIn('publish_result(', self.text_of(answer))
                    self.assertNotIn('TYPHON_RETURNABLE', self.text_of(answer))

    async def test_snapshot_hints_are_specific_to_the_displayed_type(self):
        await self.catalog_ready()
        hint = '`print(obj)` for a local preview or `publish_result(obj)`'
        for package, group, count in [('Pillow', 'pixels', 1), ('Documents', 'docx_more', 1),
                                      ('Pydub', 'filters', 1), ('ThreeD', 'rare', 4)]:
            with self.subTest(package=package, section=group):
                _, answer = await self.call('describe_package', package=package, section=group)
                self.assertEqual(self.text_of(answer).count(hint), count)

        # Both packages describe numpy.ndarray. Only OpenCV can export it.
        for package, expected in [('OpenCV', True), ('Matplotlib', False)]:
            with self.subTest(package=package):
                _, answer = await self.call('describe_package', package=package)
                _, heading, rest = self.text_of(answer).partition('## numpy.ndarray\n')
                self.assertTrue(heading)
                self.assertEqual(hint in rest.partition('\n## ')[0], expected)
