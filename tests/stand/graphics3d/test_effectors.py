# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эффекторы модуля трёхмерной графики на стенде (арх §6, §9): распознавание по байтам при любой подсказке, цена в
токенах по шапке, кодеки форматов в пуле воркеров (файл → `.m3d` с отчётом кодека → файл), EXR и HDR ↔ float-сырьё.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import array
import struct

from kernel.multimodal import EffectorRouteError
from tests._support.waiting import within
from tests.stand.graphics3d._support import Graphics3dStandCase

#: Формат либы → подсказка, которую должно дать распознавание.
RECOGNIZED = {'m3d': 'model/x-m3d', 'glb': 'model/gltf-binary', 'obj': 'model/obj', 'stl': 'model/stl',
              'ply': 'model/ply', '3mf': 'model/3mf', 'dxf': 'image/vnd.dxf', 'sat': 'model/x-sat'}


class RecognitionStand(Graphics3dStandCase):
    def detect(self, chunk):
        return self.kernel.multimodal.kernel_detect_content_type_or_ambiguity_non_atomic(chunk).content_type

    async def test_formats_are_recognized_by_bytes_whatever_the_hint(self):
        scene = self.scene()
        for fmt, hint in RECOGNIZED.items():
            if fmt == 'dxf':
                spline = self.m3d.Spline([self.m3d.SplineVertex(p) for p in ((0, 0, 0), (1, 0, 0), (1, 0, 1))], closed=True)
                scene.add(spline, name='outline')
            chunk = self.chunk(self.encoded(fmt, scene), 'application/octet-stream', 'bin')
            ok, answer = self.effector('analyzer_model_is_content').try_invoke(chunk)
            if fmt == '3mf' and not ok:
                answer = await within(self.effector('analyzer_model_is_content').invoke_async(chunk))
            self.assertEqual(answer['value'], hint, fmt)

    async def test_dxf_recognition_respects_comment_pairs(self):
        identify = self.effector('analyzer_model_is_content')
        for prefix in (b'999\nfile\n', b'\xef\xbb\xbf999\r\n\r\n999\r\nSECTION\r\n'):
            data = prefix + b'  0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n'
            ok, answer = identify.try_invoke(self.chunk(data, None, 'bin'))
            self.assertTrue(ok)
            self.assertEqual(answer['value'], RECOGNIZED['dxf'])
        _, answer = identify.try_invoke(self.chunk(b'999\n0\nSECTION\n', None, 'bin'))
        self.assertIsNone(answer['value'])

    async def test_gltf_json_and_text_m3d(self):
        written = self.m3d.FORMATS['gltf'].encode(self.scene())
        chunk = self.chunk(bytes(written.files[written.main]), None, 'bin')
        answer = await within(self.effector('analyzer_model_is_content').invoke_async(chunk))
        self.assertEqual(answer['value'], 'model/gltf+json')
        text = self.m3d.encode_m3d(self.scene(), text=True)
        ok, answer = self.effector('analyzer_model_is_content').try_invoke(self.chunk(text, None, 'bin'))
        self.assertEqual(answer['value'], 'model/x-m3d')

    async def test_text_and_pictures_are_not_scenes(self):
        for data in (b'just some text bytes', b'\x89PNG\r\n\x1a\n' + bytes(40), b'{"name": "not gltf"}',
                     b'700 0 1 0\n@99 not a counted string\n1 1e-6 1e-10\n'):
            ok, answer = self.effector('analyzer_model_is_content').try_invoke(self.chunk(data, None, 'bin'))
            self.assertTrue(ok, data)
            self.assertIsNone(answer['value'], data)

    async def test_tokens_do_not_grow_with_triangles(self):
        small = self.chunk(self.encoded('glb'), 'model/gltf-binary', 'glb')
        scene = self.scene()
        scene.add_sphere(name='ball', radius=0.5, segments=128, rings=64)
        big = self.chunk(self.encoded('glb', scene), 'model/gltf-binary', 'glb')
        tokens = self.kernel.multimodal.kernel_get_chunk_tokens_non_atomic
        self.assertEqual(tokens(small), tokens(big))
        self.assertGreater(tokens(small), 20)

    async def test_exr_tokens_by_the_header(self):
        h = self.m3d.Homeostasis()
        exr = importlib_exr(self)
        data = exr.encode_exr(40, 30, {'R': [0.5] * 1200, 'G': [0.5] * 1200, 'B': [0.5] * 1200}, h)
        chunk = self.chunk(data, 'image/x-exr', 'exr')
        self.assertEqual(self.kernel.multimodal.kernel_get_chunk_tokens_non_atomic(chunk), 2)


def names_of(node):
    """Имена узлов поддерева."""
    out, stack = set(), list(node.children)
    while stack:
        current = stack.pop()
        out.add(current.name)
        stack.extend(current.children)
    return out


def importlib_exr(case):
    import importlib
    return importlib.import_module('modules.graphics3d.lib.micro3d.image.exr')


class CodecStand(Graphics3dStandCase):
    async def test_dxf_worker_round_trip_preserves_closure_and_conversion_report(self):
        data = b"0\nSECTION\n2\nENTITIES\n0\nCIRCLE\n10\n2\n20\n5\n40\n10\n0\nENDSEC\n0\nEOF\n"
        source = self.chunk(data, 'image/vnd.dxf', 'dxf')
        read = self.effector('decoder_model_vnd_dxf')
        scene = await within(read.invoke_async(source))
        found, report = scene.meta.find_visible('graphics3d.report')
        self.assertTrue(found)
        self.assertIn('approximated', str(report))
        written = await within(self.effector('encoder_model_vnd_dxf').invoke_async(scene))
        self.assertEqual(written.type_hint, 'image/vnd.dxf')
        found, report = written.meta.find_visible('graphics3d.report')
        self.assertTrue(found)
        self.assertIn('chords', str(report))
        back = await self.decoded(await within(read.invoke_async(written)))
        outline, = [n.payload for n in back.iter_nodes() if isinstance(n.payload, self.m3d.Spline)]
        self.assertTrue(outline.closed)
        self.assertGreater(len(outline.verts), 8)

    async def test_glb_decodes_to_m3d_with_a_codec_report(self):
        chunk = self.chunk(self.encoded('glb'), 'model/gltf-binary', 'glb')
        m3d = await within(self.effector('decoder_model_gltf_binary').invoke_async(chunk))
        self.assertEqual(m3d.type_hint, 'model/x-m3d')
        found, report = m3d.meta.find_visible('graphics3d.report')
        self.assertTrue(found)
        self.assertEqual(set(report), {'read', 'skipped', 'warnings', 'text'})
        names = names_of((await self.decoded(m3d)).root)
        self.assertTrue({'plate', 'leg'} <= names, names)

    async def test_every_writable_format_round_trips_through_m3d(self):
        m3d = self.chunk(self.m3d.encode_m3d(self.scene()), 'model/x-m3d', 'm3d')
        for name, decoder in (('stl', 'decoder_model_stl'), ('ply', 'decoder_model_ply'),
                              ('3mf', 'decoder_model_3mf'), ('gltf_binary', 'decoder_model_gltf_binary'),
                              ('x_sat', 'decoder_model_x_sat')):
            written = await within(self.effector(f'encoder_model_{name}').invoke_async(m3d))
            back = await within(self.effector(decoder).invoke_async(written))
            self.assertEqual(back.type_hint, 'model/x-m3d', name)
            scene = await self.decoded(back)
            self.assertTrue(scene.root.children, name)

    async def test_obj_writes_main_file_first_with_neighbours(self):
        m3d = self.chunk(self.m3d.encode_m3d(self.scene()), 'model/x-m3d', 'm3d')
        out = await within(self.effector('encoder_model_obj').invoke_async(m3d))
        out = out if isinstance(out, list) else [out]
        self.assertEqual(out[0].type_hint, 'model/obj')
        self.assertIn(b'v ', bytes(await out[0].read_all_async())[:4096])

    async def test_router_does_not_route_through_multi_file_encoders(self):
        route = self.kernel.multimodal.kernel_find_route_non_atomic('model/stl', 'model/gltf-binary')
        self.assertEqual(tuple(route.names), ('decoder_model_stl', 'encoder_model_gltf_binary'))
        encoder = self.effector('encoder_model_obj')
        self.assertFalse(encoder.routable)

    async def test_sat_effectors_are_explicit_and_have_no_preview_route(self):
        for name in ('encoder_model_x_sat', 'decoder_model_x_sat'):
            effector = self.effector(name)
            self.assertFalse(effector.routable)
            self.assertEqual(effector.execution, 'pool_only')
        route = self.kernel.multimodal.kernel_find_route_non_atomic
        for source, dest in (('model/x-sat', 'model/x-m3d'), ('model/x-m3d', 'model/x-sat'),
                             ('model/x-sat', 'image/bgra8'), ('model/x-sat', 'text/plain')):
            with self.subTest(source=source, dest=dest), self.assertRaises(EffectorRouteError):
                route(source, dest)


class PictureStand(Graphics3dStandCase):
    async def test_exr_round_trips_through_float_raw(self):
        exr = importlib_exr(self)
        h = self.m3d.Homeostasis()
        red = [0.25 * (index % 4) for index in range(12)]
        data = exr.encode_exr(4, 3, {'R': red, 'G': [1.5] * 12, 'B': [0.0] * 12}, h, pixel_type='float')
        raw = await within(self.effector('decoder_image_x_exr').invoke_async(self.chunk(data, 'image/x-exr', 'exr')))
        self.assertEqual(raw.type_hint, 'image/bgra32f')
        found, info = raw.meta.find_visible('images.raw')
        self.assertTrue(found)
        self.assertEqual((info['width_px'], info['height_px'], info['pixel_format']), (4, 3, 'bgra32f'))
        pixels = array.array('f')
        pixels.frombytes(bytes(await raw.read_all_async()))
        self.assertEqual(list(pixels[2::4]), red)                     # R — третий канал BGRA
        self.assertEqual(list(pixels[1::4]), [1.5] * 12)               # HDR-значение > 1 не обрезано
        back = await within(self.effector('encoder_image_x_exr').invoke_async(raw))
        width, height, channels = exr.decode_exr_channels(bytes(await back.read_all_async()), h)
        self.assertEqual((width, height), (4, 3))
        self.assertEqual(list(channels['R']), red)

    async def test_hdr_decodes_and_encodes(self):
        hdr = __import__('importlib').import_module('modules.graphics3d.lib.micro3d.image.hdr')
        h = self.m3d.Homeostasis()
        data = hdr.encode_hdr(8, 2, 3, [0.5] * 48, h)
        raw = await within(self.effector('decoder_image_vnd_radiance').invoke_async(
            self.chunk(data, 'image/vnd.radiance', 'hdr')))
        self.assertEqual(raw.type_hint, 'image/bgra32f')
        back = await within(self.effector('encoder_image_vnd_radiance').invoke_async(raw))
        self.assertEqual(back.type_hint, 'image/vnd.radiance')
        self.assertEqual(struct.unpack('2s', bytes(await back.read_all_async())[:2])[0], b'#?')


class ViewsStand(Graphics3dStandCase):
    def test_invalid_new_settings_are_refused(self):
        from modules.graphics3d.schema import ViewsSettings
        for field, value in (('ao_samples', 257), ('ao_radius_px', 0), ('ao_strength', float('nan')),
                              ('ao_radius_ratio', 0), ('label_min_cap', 6)):
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, field):
                ViewsSettings(**{field: value})

    def test_picture_cost_tracks_the_selected_path_and_work(self):
        from modules.graphics3d.effectors.views import picture_cost, picture_size
        from modules.graphics3d.schema import Graphics3dSettings
        settings = Graphics3dSettings()
        native = picture_cost(settings)
        settings.viewport.hardware = False
        self.assertGreater(picture_cost(settings), native)
        settings.views.ao_strength = 0
        self.assertLess(picture_cost(settings), native)
        settings.views.size = 512
        self.assertGreater(picture_cost(settings), native)
        self.assertEqual(picture_size(256), (1024, 572))

    async def test_views_picture_of_any_scene_type(self):
        for fmt, hint in (('m3d', 'model/x-m3d'), ('glb', 'model/gltf-binary'), ('stl', 'model/stl'),
                          ('obj', 'model/obj'), ('ply', 'model/ply'), ('3mf', 'model/3mf')):
            with self.subTest(format=fmt):
                chunk = self.chunk(self.encoded(fmt), hint, fmt)
                picture = await within(self.effector('converter_model_views').invoke_async(chunk, {'size': 64}), 300)
                self.assertEqual(picture.type_hint, 'image/bgra8')
                found, info = picture.meta.find_visible('images.raw')
                self.assertTrue(found)
                self.assertEqual(info['width_px'] * info['height_px'] * 4, picture.size)
                self.assertEqual((info['width_px'], info['height_px']), (256, 188))
                found, manifest = picture.meta.find_visible('graphics3d.manifest')
                self.assertTrue(found)
                self.assertTrue(manifest, manifest)
                self.assertEqual({view for item in manifest.values() for view in item['views']},
                                 {'front', 'back', 'left', 'right', 'top', 'bottom', 'perspective'})

    def test_ao_world_radius_scales_with_the_model(self):
        import dataclasses
        from modules.graphics3d.effectors.views import markup_mode
        from modules.graphics3d.schema import ViewsSettings
        settings = dataclasses.asdict(ViewsSettings())
        modes = []
        for scale in (1, 10):
            scene = self.m3d.Scene()
            scene.add_box(size=scale, name='scaled')
            modes.append(markup_mode(scene, settings))
        ao = [next(pp for pp in mode.post if type(pp).__name__ == 'SSAO') for mode in modes]
        self.assertAlmostEqual(ao[1].radius, ao[0].radius * 10)
        self.assertEqual(ao[0].radius_px, ao[1].radius_px)

    async def test_size_is_bounded_before_the_input_is_decoded(self):
        from kernel.multimodal import EffectorInputError
        chunk = self.chunk(b'not a scene', 'model/x-m3d', 'm3d')
        for side in (0, 2049):
            with self.subTest(side=side), self.assertRaisesRegex(EffectorInputError, 'size'):
                await within(self.effector('converter_model_views').invoke_async(chunk, {'size': side}))

    def test_first_look_has_six_orthographic_and_one_perspective_camera(self):
        from modules.graphics3d.effectors.views import lib_axes, picture_views
        scene = self.scene()
        with lib_axes(scene):
            views = list(picture_views())
        self.assertEqual([v.projection for v in views], ['ortho'] * 6 + ['persp'])
        self.assertEqual(views[-1].name, 'perspective')

    def test_views_markup_level_by_settings_and_body_count(self):
        """Решение владельца 13.11: поверхности по умолчанию, тела — если тел больше порога; сетка — флагом."""
        from modules.graphics3d.effectors.views import markup_mode
        scene = self.scene()                                   # два тела
        settings = {'markup_level': 'surface', 'node_level_bodies': 20, 'wireframe': False,
                    'ao_strength': 0.5, 'ao_radius_ratio': 0.25, 'ao_radius_px': 8, 'ao_samples': 16,
                    'label_min_cap': 14}
        self.assertIn('face.surface_id', markup_mode(scene, settings).elements)
        self.assertEqual(markup_mode(scene, settings).overlays, ())
        self.assertIn('face.node_id', markup_mode(scene, dict(settings, node_level_bodies=1)).elements)
        self.assertIn('face.surface_id', markup_mode(scene, dict(settings, node_level_bodies=0)).elements)
        self.assertIn('face.node_id', markup_mode(scene, dict(settings, markup_level='node')).elements)
        self.assertEqual(len(markup_mode(scene, dict(settings, wireframe=True)).overlays), 1)
        from modules.graphics3d.lib.micro3d.render.post_light import SSAO
        self.assertTrue(any(isinstance(pp, SSAO) for pp in markup_mode(scene, settings).post))
        self.assertFalse(any(isinstance(pp, SSAO) for pp in markup_mode(scene, dict(settings, ao_strength=0)).post))

    async def test_ascii_views_have_captions(self):
        chunk = self.chunk(self.m3d.encode_m3d(self.scene()), 'model/x-m3d', 'm3d')
        text = await within(self.effector('converter_model_ascii_views').invoke_async(
            chunk, {'cols': 30, 'rows': 12}), 300)
        self.assertEqual(text.type_hint, 'text/plain')
        for view in ('[front]', '[right]', '[top]', '[iso]'):
            self.assertIn(view, text.text)
        self.assertTrue(any(ch not in ' \n[]' for ch in text.text.split('[front]')[1][:400]))

    async def test_router_gives_first_look_from_any_scene(self):
        route = self.kernel.multimodal.kernel_find_route_non_atomic('model/stl', 'image/bgra8')
        self.assertEqual(tuple(route.names), ('converter_model_views',))
        route = self.kernel.multimodal.kernel_find_route_non_atomic('model/gltf-binary', 'text/plain')
        self.assertEqual(tuple(route.names), ('converter_model_ascii_views',))
