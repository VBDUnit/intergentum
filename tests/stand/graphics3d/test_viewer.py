# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд просмотрщика сцены (арх §6.4, §8): бекенд `render_scene_view` (снимок GLB, запасная картинка, отказы
ответом), свежесть страницы либы в `.gui/viewers/graphics3d/`, манифест.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import json
import os
import struct
import tomllib

from kernel.modules import FUNCTION_ASYNC
from tests._support.frames import as_module
from tests.stand.graphics3d._support import MODULE, SOURCE_DIR, Graphics3dStandCase

VIEWER_DIR = os.path.join(SOURCE_DIR, '.gui', 'viewers', 'graphics3d')
SLOW = 300


class _Api:
    """То, что gui отдаёт бекенду просмотрщика: чанк из кадров окна (навык viewers.md §4)."""

    def __init__(self, chunk):
        self.chunk = chunk


class ViewerStand(Graphics3dStandCase):
    async def test_declared_formats_have_their_expected_viewer_behaviour(self):
        formats = importlib.import_module(f'modules.{MODULE}.formats')
        def block(tag, data):
            return struct.pack('<HI', tag, len(data) + 6) + data
        vertices = block(0x4110, struct.pack('<H9f', 3, 0, 0, 0, 1, 0, 0, 0, 1, 0))
        faces = block(0x4120, struct.pack('<5H', 1, 0, 1, 2, 0))
        three_ds = block(0x4d4d, block(0x3d3d, block(0x4000, b'triangle\0' + block(0x4100, vertices + faces))))
        for fmt in formats.MODELS:
            if fmt.lib == '3ds':
                data = three_ds
            elif fmt.lib == 'dxf':
                scene = self.m3d.Scene()
                scene.add(self.m3d.Spline([self.m3d.SplineVertex(p) for p in
                    ((0, 0, 0), (1, 0, 0), (1, 0, 1))], closed=True), name='outline')
                data = self.encoded(fmt.lib, scene)
            else:
                data = self.encoded(fmt.lib)
            for hint in (None, 'application/octet-stream', 'image/png'):
                with self.subTest(format=fmt.hint, hint=hint):
                    chunk = self.chunk(data, hint, fmt.extensions[0])
                    found = await self.kernel.multimodal.kernel_detect_content_type_or_ambiguity_async(chunk, chunk.extension)
                    self.assertEqual(found.content_type, fmt.hint)
                    kind, value = await self.view(chunk, 'glb')
                    if fmt.exchange_only:
                        self.assertEqual((kind, value), ('struct', {'error': 'not_scene'}))
                    elif kind == 'struct':
                        self.assertTrue(fmt.files, value)
                        self.assertEqual(value['error'], 'bad_input')
                    else:
                        self.assertEqual(kind, 'model/gltf-binary')
                        self.assertTrue(value.startswith(b'glTF'))

    async def test_viewer_bounds_are_world_space_after_translation(self):
        scene = self.m3d.Scene()
        scene.add_box(name='offset', width=2, height=4, depth=6, translation=(100, -200, 300))
        chunk = self.chunk(self.m3d.encode_m3d(scene), 'model/x-m3d', 'm3d')
        kind, data = await self.view(chunk, 'glb')
        self.assertEqual(kind, 'model/gltf-binary')
        size, tag = struct.unpack_from('<II', data, 12)
        self.assertEqual(tag, 0x4e4f534a)
        document = json.loads(data[20:20 + size])
        bounds = next(value['bbox'] for value in document['extensions'].values() if 'bbox' in value)
        self.assertEqual(bounds, [[99, -202, 297], [101, -198, 303]])

    async def view(self, chunk, op, args=None):
        modules = self.kernel.modules
        with as_module('gui'):
            found = {item.name: item for item in modules.kernel_get_module_public_functions_atomic(MODULE)}
            self.assertEqual(found['render_scene_view'].function_class, FUNCTION_ASYNC)
            return await modules.kernel_call_module_function_async(MODULE, 'render_scene_view', chunk.id.value, op,
                                                                    args or {}, _Api(chunk))

    async def test_glb_snapshot_reads_back_as_gltf(self):
        chunk = self.chunk(self.m3d.encode_m3d(self.scene()), 'model/x-m3d', 'm3d')
        kind, data = await self.view(chunk, 'glb')
        self.assertEqual(kind, 'model/gltf-binary')
        self.assertEqual(data[:4], b'glTF')
        names = {node.name for node in self.m3d.decode_gltf(data).scene.iter_nodes()}
        self.assertTrue({'plate', 'leg'} <= names, names)

    async def test_only_a_scene_without_its_own_lamps_gets_viewer_lighting(self):
        for light, expected in ((None, []), (self.m3d.SkyLight(), ['sky']),
                                (self.m3d.DirectionalLight(enabled=False), [])):
            with self.subTest(light=light):
                scene = self.scene()
                if light is not None:
                    scene.add_light(light=light, name='author_light')
                chunk = self.chunk(self.m3d.encode_m3d(scene), 'model/x-m3d', 'm3d')
                kind, data = await self.view(chunk, 'glb')
                self.assertEqual(kind, 'model/gltf-binary')
                size = struct.unpack_from('<I', data, 12)[0]
                viewer = json.loads(data[20:20 + size])['extensions']['MICRO3D_view']
                self.assertIs(viewer['viewerLight'], light is None)
                self.assertEqual([item['kind'] for item in viewer['lights']], expected)

    async def test_snapshot_of_a_foreign_format_with_a_lying_hint(self):
        chunk = self.chunk(self.encoded('stl'), 'application/octet-stream', 'stl')
        kind, data = await self.view(chunk, 'glb')
        self.assertEqual((kind, data[:4]), ('model/gltf-binary', b'glTF'))

    async def test_fallback_picture_without_webgl(self):
        chunk = self.chunk(self.m3d.encode_m3d(self.scene()), 'model/x-m3d', 'm3d')
        for mode in ('flat', 'hq'):
            with self.subTest(mode=mode):
                kind, data = await self.view(chunk, 'png', {'width': 64, 'height': 48, 'mode': mode})
                self.assertEqual(kind, 'image/png')
                self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')

    async def test_fallback_markup_uses_surface_default_and_restores_level(self):
        chunk = self.chunk(self.m3d.encode_m3d(self.scene()), 'model/x-m3d', 'm3d')
        args = {'width': 96, 'height': 72, 'mode': 'markup'}
        kind, surfaces = await self.view(chunk, 'png', args)
        self.assertEqual(kind, 'image/png')
        self.assertEqual(await self.view(chunk, 'png', {**args, 'state': {'level': 'surface'}}), (kind, surfaces))
        face_kind, faces = await self.view(chunk, 'png', {**args, 'state': {'level': 'face'}})
        self.assertEqual(face_kind, kind)
        self.assertNotEqual(faces, surfaces)

    async def test_expected_refusals_are_answers(self):
        scene = self.chunk(self.m3d.encode_m3d(self.scene()), 'model/x-m3d', 'm3d')
        self.assertEqual(await self.view(scene, 'rotate'), ('struct', {'error': 'unknown_op'}))
        text = self.chunk(b'not a scene at all', 'text/plain', 'txt')
        self.assertEqual(await self.view(text, 'glb'), ('struct', {'error': 'not_scene'}))
        kind, value = await self.view(scene, 'png', {'mode': 'sepia'})
        self.assertEqual((kind, value['error']), ('struct', 'bad_input'))
        self.assert_no_warnings(self.kernel)

    def test_page_is_the_fresh_copy_of_the_library_page(self):
        lib = importlib.import_module(f'modules.{MODULE}.lib.micro3d')
        with open(os.path.join(VIEWER_DIR, 'index.html'), encoding='utf-8') as stream:
            self.assertEqual(stream.read(), lib.viewer_html(), 'index.html — копия micro3d.viewer_html()')

    def test_manifest_serves_every_scene_type(self):
        formats = importlib.import_module(f'modules.{MODULE}.formats')
        with open(os.path.join(VIEWER_DIR, 'viewer.toml'), 'rb') as stream:
            manifest = tomllib.load(stream)
        self.assertEqual(sorted(manifest['types']), sorted(formats.MODEL_HINTS))
        self.assertEqual(manifest['backend'], 'render_scene_view')
        self.assertEqual(manifest['options'], {'interactive': True, 'wants_wheel': False, 'inline': True})
        self.assertTrue(os.path.exists(os.path.join(VIEWER_DIR, 'bridge.js')))
