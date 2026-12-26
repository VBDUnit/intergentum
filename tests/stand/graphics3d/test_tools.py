# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд тулов первого захода (арх §7.1, §7.5): `scene_new`, `get_viewport_screenshot` — на настоящем ядре, пуле
воркеров и модуле. Сцена — вложением ленты по полной ссылке и файлом по пути; ответ — текст и чанк.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import importlib
import os
import struct

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.multimodal import Converter, EffectorExecutionError, Field
from kernel.workers.errors import RemoteTaskTimeoutError, RemoteWorkerDiedError
from tests._support.frames import as_module
from tests._support.waiting import within
from tests.stand.graphics3d._support import Graphics3dStandCase

BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
SLOW = 300


class _ToolCalls(Graphics3dStandCase):
    async def call(self, tool, /, **arguments):
        """Вызвать тул модуля → лента его активности целиком перед удалением."""
        feeds, launched = {}, []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module=f'grab-{tool}')
        launched.append(self.launch(self.kernel, self.root, tool, tuple(arguments.items())))
        await self.wait_gone(self.kernel, launched[0], SLOW)
        return feeds['feed']

    async def answer(self, tool, /, **arguments):
        """Финальное сообщение тула: `(текст, чанки после текста)`."""
        chunks = (await self.call(tool, **arguments))[-1].chunks
        texts = [chunk.text for chunk in chunks if isinstance(chunk, TextChunk)]
        return '\n'.join(texts), tuple(chunk for chunk in chunks if not isinstance(chunk, TextChunk))

    def attach(self, tail, data, hint='model/x-m3d', extension='m3d'):
        """Вложение в ленту корневой с видимым именем `<tail>.<extension>` (как файл, который прислали агенту)."""
        chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            data, type_hint=hint, extension=extension, id_tail=tail)
        with as_module('tester'):
            self.kernel.activities.kernel_add_message_atomic(self.root, Message((chunk,), author=self.root))
        return chunk


class ToolsStand(_ToolCalls):
    # --- scene_new ---

    async def test_batch_checks_all_cameras_before_sampling(self):
        scene = self.m3d.Scene()
        scene.add_box(name='Subject', translation=(0, 0, -4))
        scene.add_camera(self.m3d.PerspectiveCamera(), name='Good')
        scene.add_camera(self.m3d.PerspectiveCamera(), name='Away', translation=(0, 0, -10))
        batch_input = self.attach('batch', self.m3d.encode_m3d(scene))
        text, chunks = await self.answer('render_scene', scene=batch_input.attachment_reference, camera='Good,Away',
                                         engine='RAYCAST', resolution_x='64', resolution_y='64')
        self.assertIn('stopped before sampling', text)
        self.assertIn('camera Away', text)
        self.assertIn('behind camera: Subject', text)
        self.assertFalse(chunks)

    async def test_report_and_visible_pixels_from_the_same_camera(self):
        s = self.m3d.Scene()
        s.add_box(name='front',translation=(0,0,-3))
        s.add_box(name='hidden',translation=(0,0,-6))
        s.add_box(name='behind',translation=(0,0,3))
        s.add_box(name='beside',translation=(10,0,-3))
        s.add_camera(self.m3d.PerspectiveCamera(near=.1,far=12),name='Hero')
        s.add_light(self.m3d.PointLight(intensity=2e6),name='Hot',translation=(0,1,-3))
        rig_input = self.attach('rig',self.m3d.encode_m3d(s))
        text,_ = await self.answer('analyze_model',scene=rig_input.attachment_reference,camera='active',object_name='hidden',
                                   resolution_x='160',resolution_y='120')
        for part in ('Hero, 160×120','subject hidden: in frame','behind camera','outside frame','Hot: POINT',
                     'high power for this distance'):
            self.assertIn(part,text)
        text, (frame,) = await self.answer('get_viewport_screenshot',scene=rig_input.attachment_reference,camera='Hero',level='OBJECT',
                                            markup='true',hardware='false',max_size='160',
                                            resolution_x='160',resolution_y='96')
        raw = frame.meta.find_visible('images.raw')[1]
        self.assertEqual((raw['width_px'], raw['height_px']), (160, 96))
        self.assertNotIn('Color samples',text)
        visible = frame.meta.find_visible('graphics3d.manifest')[1]
        self.assertTrue(any(v['node']=='front' or v['name']=='front' for v in visible.values()),visible)
        self.assertFalse(any(v['node']=='hidden' or v['name']=='hidden' for v in visible.values()),visible)
        text,_ = await self.answer('get_viewport_screenshot',scene=rig_input.attachment_reference,camera='Hero',markup='false',
                                   hardware='false',max_size='96')
        self.assertIn('Color samples',text)
        text,_ = await self.answer('render_scene',scene=rig_input.attachment_reference,camera='Hero',engine='RAYCAST',
                                   resolution_x='64',resolution_y='48')
        self.assertIn('Color samples',text)

    async def test_new_scene_is_an_empty_m3d_with_the_mask_container_and_units(self):
        text, (scene,) = await self.answer('scene_new', name='robot', unit='0.001')
        self.assertEqual(scene.type_hint, 'model/x-m3d')
        self.assertEqual(scene.visible_name, 'robot.m3d')
        self.assertIn('robot.m3d', text)
        decoded = await self.decoded(scene)
        self.assertAlmostEqual(decoded.unit, 0.001)
        masks = __import__('modules.graphics3d.lib.micro3d_masks', fromlist=['container'])
        self.assertIsNotNone(masks.container(decoded, create=False), 'контейнер масок — как у фасада')
        self.assertEqual(masks.mask_nodes(decoded), [], 'сцена пустая')

    async def test_new_scene_unit_default_and_refusals(self):
        _, (scene,) = await self.answer('scene_new', name='room.m3d')       # расширение в имени — не удваивается
        self.assertEqual(scene.visible_name, 'room.m3d')
        self.assertAlmostEqual((await self.decoded(scene)).unit, 1.0)        # умолчание `[scene].unit`
        text, chunks = await self.answer('scene_new', name='x', unit='-1')
        self.assertEqual(chunks, ())
        self.assertIn('unit', text)
        text, chunks = await self.answer('scene_new', name='   ')
        self.assertEqual(chunks, ())
        self.assertIn('name', text)

    # --- get_viewport_screenshot ---

    async def test_screenshot_of_an_attachment_by_name(self):
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        text, (frame,) = await self.answer('get_viewport_screenshot', scene=desk_input.attachment_reference, max_size='96')
        self.assertEqual(frame.type_hint, 'image/bgra8')
        self.assertEqual(frame.visible_name.rsplit('.', 1)[0], 'desk_viewport')
        found, info = frame.meta.find_visible('images.raw')
        self.assertTrue(found)
        self.assertEqual(info['width_px'] * info['height_px'] * 4, frame.size)
        found, manifest = frame.meta.find_visible('graphics3d.manifest')
        self.assertTrue(found)
        self.assertTrue(manifest)
        self.assertIn('desk.m3d', text)
        nodes = {entry['node'] for entry in manifest.values()}
        self.assertTrue(nodes & {'plate', 'leg'}, manifest)
        for short in manifest:
            self.assertIn(f'  {short}', text, 'каждое короткое имя — в списке ответа')

    # --- render_preview: рассмотреть сцену или деталь, ничего не меняя (арх §7.5) ---

    async def test_preview_frames_one_object_close_up(self):
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        text, (whole,) = await self.answer('render_preview', scene=desk_input.attachment_reference, size='64')
        found, manifest = whole.meta.find_visible('graphics3d.manifest')
        self.assertEqual({entry['node'] for entry in manifest.values()}, {'plate', 'leg'})
        self.assertIn('SIDES'.lower(), text)
        self.assertIn('192x168', text)
        text, (close,) = await self.answer('render_preview', scene=desk_input.attachment_reference, objects='leg', views='front, top',
                                           projection='PERSP', size='64')
        self.assertEqual(close.visible_name.rsplit('.', 1)[0], 'desk_preview')
        found, near = close.meta.find_visible('graphics3d.manifest')
        leg = sum(entry['pixels'] for entry in near.values() if entry['node'] == 'leg')
        leg_whole = sum(entry['pixels'] for entry in manifest.values() if entry['node'] == 'leg') / 3
        self.assertGreater(leg, leg_whole, 'на кадре детали она крупнее, чем на виде всей сцены')
        self.assertIn('leg', text)
        self.assertIn('PERSP', text)

    async def test_preview_legend_limit_counts_each_visible_item_once(self):
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        settings = importlib.import_module('modules.graphics3d.state').SETTINGS.views
        settings.preview_legend_limit = 2
        text, (frame,) = await self.answer('render_preview', scene=desk_input.attachment_reference, size='64')
        _, manifest = frame.meta.find_visible('graphics3d.manifest')
        self.assertEqual(len(manifest), 2)
        settings.preview_legend_limit = 1
        text, chunks = await self.answer('render_preview', scene=desk_input.attachment_reference, size='64')
        self.assertEqual(chunks, ())
        self.assertIn('legend limit (1 visible entries)', text)
        self.assertIn('SURFACE or OBJECT', text)

    async def test_preview_refuses_unknown_object_and_several(self):
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        text, chunks = await self.answer('render_preview', scene=desk_input.attachment_reference, objects='nope', size='64')
        self.assertEqual(chunks, ())
        self.assertIn('nope', text)
        text, chunks = await self.answer('render_preview', scene=desk_input.attachment_reference, objects='leg, plate', size='64')
        self.assertEqual(chunks, ())

    async def test_screenshot_levels_and_views(self):
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        text, (frame,) = await self.answer('get_viewport_screenshot', scene=desk_input.attachment_reference, level='object', views='top',
                                           max_size='96')
        found, manifest = frame.meta.find_visible('graphics3d.manifest')
        nodes = {entry['node'] for entry in manifest.values()}
        self.assertTrue(nodes and nodes <= {'plate', 'leg'}, manifest)          # детали целиком, по имени узла
        self.assertIn('top', text)
        text, (frame,) = await self.answer('get_viewport_screenshot', scene=desk_input.attachment_reference, level='MATERIAL',
                                           max_size='96')
        self.assertEqual(frame.type_hint, 'image/bgra8')

    async def test_screenshot_collage_plain_quality_and_the_engine(self):
        """Коллаж нескольких ракурсов, включение разметки и фактический путь рендера."""
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        text, (frame,) = await self.answer('get_viewport_screenshot', scene=desk_input.attachment_reference, max_size='128',
                                           hardware='false')
        self.assertIn('scanline', text)
        self.assertIn('default views', text)
        self.assertIn('128x168', text)
        single = await self.answer('get_viewport_screenshot', scene=desk_input.attachment_reference, views='top', max_size='128',
                                   hardware='false')
        found, width = frame.meta.find_visible('image.width')
        found_single, width_single = single[1][0].meta.find_visible('image.width')
        if found and found_single:
            self.assertGreaterEqual(width, width_single, 'коллаж 2×2 — не уже одного вида')
        text, chunks = await self.answer('get_viewport_screenshot', scene=desk_input.attachment_reference, max_size='128',
                                         views='sides', markup='false', hardware='true')
        if not chunks:
            self.assertIn('GPU viewport could not render:', text)
            self.assertIn('hardware=false', text)
            return
        (frame,) = chunks
        self.assertIn('normal quality', text)
        found, engines = frame.meta.find_visible('graphics3d.render_engines')
        self.assertTrue(found and engines)
        expected = {'native': 'graphics card', 'native_software': 'software GPU driver'}
        for engine in engines:
            self.assertIn(engine, expected)
            self.assertIn(expected[engine], text.splitlines()[0])
        self.assertNotIn('In the picture', text, 'без разметки — без легенды граней')
        self.assertEqual(frame.type_hint, 'image/bgra8')

    async def test_screenshot_of_a_foreign_format_and_a_file_path(self):
        chair_input = self.attach('chair', self.encoded('glb'), 'application/octet-stream', 'glb')     # подсказка лжёт — тип по байтам
        _, (frame,) = await self.answer('get_viewport_screenshot', scene=chair_input.attachment_reference, max_size='96')
        self.assertEqual(frame.type_hint, 'image/bgra8')
        path = os.path.join(self.tmp_dir('scenes'), 'lamp.stl')
        with open(path, 'wb') as handle:
            handle.write(self.encoded('stl'))
        _, (frame,) = await self.answer('get_viewport_screenshot', scene=path, max_size='96')
        self.assertEqual(frame.visible_name.rsplit('.', 1)[0], 'lamp_viewport')

    async def test_screenshot_of_the_newest_version(self):
        small = self.m3d.Scene()
        small.add_box(name='old', width=1, height=1, depth=1)
        first = self.attach('desk', self.m3d.encode_m3d(small))
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        text, chunks = await self.answer('get_viewport_screenshot', scene='desk.m3d')
        self.assertEqual(chunks, ())
        self.assertIn(first.attachment_reference, text)
        self.assertIn(desk_input.attachment_reference, text)
        _, (frame,) = await self.answer('get_viewport_screenshot', scene=desk_input.attachment_reference, level='OBJECT', max_size='96')
        found, manifest = frame.meta.find_visible('graphics3d.manifest')
        self.assertEqual({entry['node'] for entry in manifest.values()}, {'plate', 'leg'})
        self.assertTrue(frame.visible_name.startswith('desk_viewport'), frame.visible_name)

    async def test_screenshot_with_a_scene_camera(self):
        scene = self.scene()
        with scene.edit():
            camera = scene.add_camera(name='front_cam', translation=(0, 0.5, 6))
        self.assertIsNotNone(camera)
        desk_input = self.attach('desk', self.m3d.encode_m3d(scene))
        text, (frame,) = await self.answer('get_viewport_screenshot', scene=desk_input.attachment_reference, camera='front_cam',
                                           max_size='96')
        found, info = frame.meta.find_visible('images.raw')
        self.assertEqual((info['width_px'], info['height_px']), (96, 72), 'пропорция кадра рендера 640×480')
        self.assertIn('front_cam', text)
        text, chunks = await self.answer('get_viewport_screenshot', scene=desk_input.attachment_reference, camera='nope', max_size='96')
        self.assertEqual(chunks, ())
        self.assertIn('front_cam', text, 'отказ с перечнем камер')

    async def test_screenshot_refusals_in_words(self):
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        notes_input = self.attach('notes', b'just some text, not a scene', 'text/plain', 'txt')
        cases = (({'scene': 'missing.m3d'}, 'missing.m3d'),
                 ({'scene': notes_input.attachment_reference}, 'not a 3D scene'),
                 ({'scene': desk_input.attachment_reference, 'level': 'shiny'}, 'level'),
                 ({'scene': desk_input.attachment_reference, 'views': 'sideways'}, 'sideways'),
                 ({'scene': desk_input.attachment_reference, 'views': 'top', 'camera': 'c'}, "no camera named 'c'"),
                 ({'scene': desk_input.attachment_reference, 'markup': 'maybe'}, 'markup'),
                 ({'scene': desk_input.attachment_reference, 'max_size': '5'}, 'max_size'),
                 ({'scene': '/no/such/file.m3d'}, '/no/such/file.m3d'))
        for arguments, expected in cases:
            with self.subTest(arguments=arguments):
                text, chunks = await self.answer('get_viewport_screenshot', **arguments)
                self.assertEqual(chunks, ())
                self.assertIn(expected, text)
        self.assert_no_warnings(self.kernel)

    async def test_refusals_inside_effectors_are_silent(self):
        """Отказ по вине входа внутри эффектора (нет камеры, битый файл) — штатный `EffectorInputError`: агенту
        словами, оператору — ни одного ERROR (решение владельца 06.11)."""
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        broken_input = self.attach('broken', b'M3D\0' + b'\xff' * 64)
        text, chunks = await self.answer('get_viewport_screenshot', scene=desk_input.attachment_reference, camera='nope', max_size='96')
        self.assertEqual(chunks, ())
        self.assertIn('no camera', text)
        text, chunks = await self.answer('get_viewport_screenshot', scene=broken_input.attachment_reference, max_size='96')
        self.assertEqual(chunks, ())
        self.assertIn('does not read', text)
        self.assert_no_warnings(self.kernel)

    # --- render_scene ---

    async def test_render_scene_with_a_camera_and_engines(self):
        scene = self.scene()
        with scene.edit():
            scene.add_camera(name='front_cam', translation=(0, 0.5, 6))
        desk_input = self.attach('desk', self.m3d.encode_m3d(scene))
        for engine in ('WORKBENCH', 'RAYCAST', 'CYCLES', 'RAYTRACE'):
            with self.subTest(engine=engine):
                text, (frame,) = await self.answer('render_scene', scene=desk_input.attachment_reference, engine=engine.lower(),
                                                   resolution_x='64', resolution_y='48', camera='front_cam')
                self.assertEqual(frame.type_hint, 'image/png')
                self.assertTrue(frame.visible_name.startswith('desk_render'), frame.visible_name)
                found, info = frame.meta.find_visible('graphics3d.render_progress')
                self.assertEqual((info['width_px'], info['height_px'], info['final']), (64, 48, True))
                self.assertIn(engine, text)
                if engine in ('CYCLES', 'RAYTRACE'):
                    self.assertIn('Samples per pixel side: 1.', text)
                else:
                    self.assertNotIn('samples per pixel side', text.lower())
                self.assertFalse(frame.meta.find_visible('graphics3d.manifest')[1], 'финал — без разметки')

    async def test_scene_lit_render_applies_saved_postprocessing(self):
        scene = self.m3d.Scene()
        scene.auto_exposure = False
        scene.add_box(material=self.m3d.StandardMaterial('Red', base_color=(0.8, 0.1, 0.05)))
        scene.add_camera(name='Front', translation=(0, 0, 4))
        png = importlib.import_module('modules.graphics3d.lib.micro3d.image.png')
        organism = importlib.import_module('modules.graphics3d.lib.micro3d.core.limits').Homeostasis
        scene.set_postprocess([self.m3d.Saturation(s=0)])
        gray_input = self.attach('gray', self.m3d.encode_m3d(scene))
        scene.set_postprocess([])
        color_input = self.attach('color', self.m3d.encode_m3d(scene))
        for engine, samples in (('RAYCAST', None), ('PROGRESSIVE', '2')):
            with self.subTest(engine=engine):
                pixels = []
                for source in (gray_input.attachment_reference, color_input.attachment_reference):
                    options = dict(samples=samples) if samples else {}
                    _, (frame,) = await self.answer('render_scene', scene=source, engine=engine, camera='Front',
                                                     resolution_x='64', resolution_y='48', **options)
                    result = png.decode_png(bytes(await frame.read_all_async()), organism())
                    pixels.append(result.texel(32, 24))
                gray, color = pixels
                self.assertEqual(gray[0], gray[1])
                self.assertEqual(gray[1], gray[2])
                self.assertGreater(color[0] - color[1], 12)

    async def test_render_scene_shows_its_progress_in_its_feed(self):
        """Ход — новыми сообщениями: опорные кадры целиком и между ними новые тайлы кусками; кусок совпадает с тем же
        местом итогового кадра пиксель в пиксель (решение владельца 13.11)."""
        scene = self.scene()
        # Whole-frame HDR metering can change the final display after a tile was sent.
        scene.auto_exposure = False
        with scene.edit():
            scene.add_camera(name='front_cam', translation=(0, 0.5, 6))
        desk_input = self.attach('desk', self.m3d.encode_m3d(scene))
        feed = await self.call('render_scene', scene=desk_input.attachment_reference, engine='raycast', resolution_x='320',
                               resolution_y='240', camera='front_cam')
        progress_of = lambda message: {key.name: value for key, value in message.meta}.get('graphics3d.render_progress')
        shown = [message for message in feed if progress_of(message) is not None]
        layers = [progress_of(message)['layer'] for message in shown]
        self.assertEqual(layers[0], 'key', layers)
        self.assertIn('tiles', layers, layers)
        last = shown[-1]
        self.assertNotIn('no_forward', {key.name for key, _ in last.meta}, 'ход — обычное сообщение')
        self.assertIn('Rendering:', last.chunks[0].text)
        progress = progress_of(last)
        self.assertEqual((progress['width_px'], progress['height_px']), (320, 240))
        self.assertTrue(all(progress_of(message)['tile_size_px'] == 64 for message in shown))
        self.assertTrue(all(len(box) == 4 for box in progress['active']), progress)
        png = importlib.import_module('modules.graphics3d.lib.micro3d.image.png')
        organism = importlib.import_module('modules.graphics3d.lib.micro3d.core.limits').Homeostasis
        final = png.decode_png(bytes(await feed[-1].chunks[-1].read_all_async()), organism())
        self.assertEqual(feed[-1].chunks[-1].type_hint, 'image/png', 'итог — последним сообщением')
        checked = 0
        for message in shown:
            meta = progress_of(message)
            if meta['layer'] != 'tiles':
                continue
            pieces = [chunk for chunk in message.chunks if getattr(chunk, 'type_hint', '') == 'image/png']
            self.assertEqual(len(pieces), len(meta['boxes']))
            for chunk, (x0, y0, x1, y1) in zip(pieces, meta['boxes']):
                piece = png.decode_png(bytes(await chunk.read_all_async()), organism())
                self.assertEqual((piece.width, piece.height), (x1 - x0, y1 - y0))
                for row in range(y1 - y0):
                    want = bytes(final.data[((y0 + row) * final.width + x0) * 4:((y0 + row) * final.width + x1) * 4])
                    got = bytes(piece.data[row * piece.width * 4:(row + 1) * piece.width * 4])
                    self.assertEqual(got, want, f'тайл {(x0, y0, x1, y1)}, строка {row}')
                checked += 1
        self.assertGreater(checked, 0)

    async def test_render_live_with_processes_shows_one_box_per_process(self):
        """Многопроцессный рендер (арх §3.1, `[render].max_processes`): тайлов «в работе» — по одному на процесс (голова
        очереди воркера), кадр — тот же, что в одном процессе."""
        scene = self.scene()
        with scene.edit():
            scene.add_camera(name='front_cam', translation=(0, 0.5, 6))
        chunk = self.chunk(self.m3d.encode_m3d(scene), 'model/x-m3d', 'm3d')
        frames = {}
        for workers in (1, 3):
            active, last = [], None
            parameters = {'camera': 'front_cam', 'width': 160, 'height': 120, 'engine': 'RAYTRACE', 'workers': workers,
                          'progress_every': 0.1}
            async with self.effector('converter_model_render_live').session_async(chunk, parameters) as session:
                async for frame in session:
                    found, progress = frame.meta.find_visible('graphics3d.render_progress')
                    active.append(len(progress['active']))
                    last = frame
            frames[workers] = bytes(await last.read_all_async())
            self.assertLessEqual(max(active), workers, active)
            if workers > 1:
                self.assertIn(workers, active, 'в разгар рендера заняты все процессы')
        png = importlib.import_module('modules.graphics3d.lib.micro3d.image.png')
        organism = importlib.import_module('modules.graphics3d.lib.micro3d.core.limits').Homeostasis
        one, many = (png.decode_png(frames[n], organism()) for n in (1, 3))
        self.assertEqual(bytes(one.data), bytes(many.data), 'кадр не зависит от числа процессов')

    async def test_render_scene_progressive_goes_by_passes(self):
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        feed = await self.call('render_scene', scene=desk_input.attachment_reference, engine='PROGRESSIVE', samples='3',
                               resolution_x='48', resolution_y='32', seed='17')
        progress_of = lambda message: {key.name: value for key, value in message.meta}.get('graphics3d.render_progress')
        shown = [progress_of(message) for message in feed if progress_of(message) is not None]
        self.assertEqual(shown[0]['unit'], 'passes', shown)
        self.assertTrue(all('tile_size_px' not in progress for progress in shown))
        self.assertEqual(feed[-1].chunks[-1].type_hint, 'image/png')
        self.assertIn('Passes with one path per pixel: 3.', feed[-1].chunks[0].text)
        self.assertIn('Sampling seed: 17.', feed[-1].chunks[0].text)
        text, chunks = await self.answer('render_scene', scene=desk_input.attachment_reference, engine='PROGRESSIVE', views='top')
        self.assertEqual(chunks, ())
        self.assertIn('one camera frame', text)

    async def test_render_ascii_views_camera_and_refusals(self):
        scene = self.scene()
        with scene.edit():
            scene.add_camera(name='front_cam', translation=(0, 0.5, 6))
        desk_input = self.attach('desk', self.m3d.encode_m3d(scene))
        text, chunks = await self.answer('render_ascii', scene=desk_input.attachment_reference, views='top, front', cols='30', rows='12')
        self.assertEqual(chunks, ())
        self.assertIn('[top]', text)
        self.assertIn('[front]', text)
        text = (await self.answer('render_ascii', scene=desk_input.attachment_reference, camera='front_cam', mode='block', cols='30',
                                  rows='12'))[0]
        self.assertIn('[camera front_cam]', text)
        self.assertGreater(len(set(text.split('[camera front_cam]')[1].strip())), 2, 'кадр не пустой')
        for arguments, expected in (({'mode': 'sparkle'}, 'mode'), ({'cols': '5'}, 'cols'), ({'ramp': 'x'}, 'ramp')):
            with self.subTest(arguments=arguments):
                text, chunks = await self.answer('render_ascii', scene=desk_input.attachment_reference, **arguments)
                self.assertIn(expected, text)
        self.assert_no_warnings(self.kernel)

    async def test_render_scene_collage_and_refusals(self):
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        text, (frame,) = await self.answer('render_scene', scene=desk_input.attachment_reference, views='top, iso', resolution_x='128',
                                           resolution_y='64')
        self.assertIn('top, iso', text)
        png = await frame.read_all_async()
        width, height = struct.unpack_from('>II', png, 16)
        self.assertNotEqual((width, height), (128, 64), 'сетка с подписями меняет размер')
        self.assertIn(f'{width}x{height}', text)
        cases = (({'engine': 'blender_internal'}, 'engine'), ({'resolution_x': '9'}, 'resolution_x'),
                 ({'samples': '100'}, 'samples'), ({'views': 'top', 'camera': 'c'}, "no camera named 'c'"),
                 ({'views': 'iso, nowhere'}, "unknown view 'nowhere'"))
        for arguments, expected in cases:
            with self.subTest(arguments=arguments):
                text, chunks = await self.answer('render_scene', scene=desk_input.attachment_reference, **arguments)
                self.assertEqual(chunks, ())
                self.assertIn(expected, text)
        self.assert_no_warnings(self.kernel)

    async def test_mixed_previews_and_ascii_resolve_cameras_and_presets(self):
        scene = self.scene()
        with scene.edit():
            scene.add_camera(name='front', translation=(0, 0.5, 6))
            scene.add_camera(name='Detail, close', translation=(0, 0.5, 3))
        desk_input = self.attach('desk', self.m3d.encode_m3d(scene))
        text, (collage,) = await self.answer('render_preview', scene=desk_input.attachment_reference, size='64',
                                             camera='front', views='iso', objects='leg')
        self.assertIn('leg', text)
        self.assertEqual(collage.type_hint, 'image/bgra8')
        self.assertIn('128x84', text)
        feed = await self.call('get_viewport_screenshot', scene=desk_input.attachment_reference, max_size='64',
                               views='front, camera:"Detail, close"', hardware='false')
        images = [chunk for message in feed if any(key.name == 'forward_group' for key, _ in message.meta)
                  for chunk in message.chunks if chunk.type_hint == 'image/bgra8']
        self.assertEqual([image.meta.find_visible('graphics3d.shot')[1]['label'] for image in images],
                         ['front', 'camera Detail, close'])
        text, _ = await self.answer('render_ascii', scene=desk_input.attachment_reference, camera='Detail, close', views='quad')
        self.assertEqual([line for line in text.splitlines() if line.startswith('[') and line.endswith(']')],
                         ['[camera Detail, close]', '[front]', '[right]', '[top]', '[iso]'])

    async def test_progressive_separate_frames_keep_dimensions_and_independent_progress(self):
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        feed = await self.call('render_scene', scene=desk_input.attachment_reference, views='front, iso', layout='frames',
                               engine='PROGRESSIVE', samples='2', resolution_x='64', resolution_y='40')
        finals = [chunk for message in feed if any(key.name == 'forward_group' for key, _ in message.meta)
                  for chunk in message.chunks if chunk.type_hint == 'image/png']
        self.assertEqual(len(finals), 2, feed[-1].chunks)
        for index, (frame, name) in enumerate(zip(finals, ('front', 'iso')), 1):
            self.assertEqual(struct.unpack_from('>II', await frame.read_all_async(), 16), (64, 40))
            self.assertEqual(frame.meta.find_visible('graphics3d.shot')[1]['label'], name)
            self.assertTrue(frame.visible_name.endswith(f'_{index:02}.png'), frame.visible_name)
        progress = [value for message in feed for key, value in message.meta
                    if key.name == 'graphics3d.render_progress' and 'shot' in value and not value['final']]
        self.assertEqual({item['shot']['index'] for item in progress}, {1, 2})
        self.assertEqual({(item['unit'], item['total']) for item in progress}, {('passes', 2)})
        for message in feed:
            meta = {key.name: value for key, value in message.meta}
            update = meta.get('graphics3d.render_progress')
            if update and not update['final']:
                self.assertTrue(meta.get('no_forward'))

    async def test_tools_are_registered_as_canon_says(self):
        tools = (('scene_new', 'scene_objects', 120), ('get_viewport_screenshot', 'scene_view', 660),
                 ('render_preview', 'scene_view', 660), ('render_ascii', 'scene_render', 660),
                 ('render_scene', 'scene_render', 3600))
        for name, group, timeout in tools:
            info = self.kernel.tools.kernel_get_tool_info_atomic(name)
            self.assertTrue(info.external)
            self.assertFalse(info.required)
            self.assertEqual(info.group, group)
            self.assertEqual(info.default_timeout, timeout)
            meta = dict(info.meta)
            self.assertEqual(tuple(meta['auto_export_mark']), ('filesystem',))
            self.assertEqual(tuple(meta['auto_import_mark']), ('filesystem',))


class RenderQueueTimeoutStand(Graphics3dStandCase):
    OVERRIDES = {'multimodal_pool_task_timeout': 0.4}

    async def test_final_frame_waits_in_the_real_render_queue(self):
        locks = importlib.import_module('modules.graphics3d.effectors.external_environment.render_lock')
        chunk = self.chunk(self.m3d.encode_m3d(self.scene()), 'model/x-m3d', 'm3d')
        params = {'width': 64, 'height': 48, 'engine': 'CYCLES', 'workers': 2, 'progress': False}
        effector = self.effector('converter_model_render_live')
        async with effector.session_async(chunk, params) as session:
            with locks.render_lock():
                waiting = asyncio.create_task(anext(session))
                await asyncio.sleep(0.8)
                queued = not waiting.done()
            frame = await within(waiting)
            self.assertTrue(queued, 'the pool default must not cancel a render in the queue')
            with self.assertRaises(StopAsyncIteration):
                await anext(session)
        _, progress = frame.meta.find_visible('graphics3d.render_progress')
        self.assertTrue(progress['final'])


class RenderFailureStand(_ToolCalls):
    def register_render(self, *, worker_timeout=None, memory_bytes=None):
        live = importlib.import_module('modules.graphics3d.effectors.live')
        state = importlib.import_module('modules.graphics3d.state')
        source, = live.effectors(state.SETTINGS)
        parameters = tuple(Field('workers', 'int', default=2) if field.name == 'workers' else field
                           for field in source.parameters.fields)
        if memory_bytes is not None:
            parameters += (Field('memory_bytes', 'int', default=memory_bytes),)
        converter = Converter(name=source.name, session=source.session_class, pairs=source.pairs,
                              execution=source.execution, output_stream=source.output_stream, parameters=parameters,
                              routable=False, lossy=source.lossy, max_duration=source.max_duration,
                              worker_task_timeout=worker_timeout or source.worker_task_timeout)
        with as_module('graphics3d'):
            self.kernel.multimodal.kernel_delete_effector_atomic(converter.name)
            self.kernel.multimodal.kernel_register_effector_atomic(converter)

    async def test_budget_of_memory_is_reported_through_the_real_worker(self):
        self.register_render(memory_bytes=4096)
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        text, chunks = await self.answer('render_scene', scene=desk_input.attachment_reference, resolution_x='256', resolution_y='256')
        self.assertFalse(chunks)
        self.assertIn('Render memory budget exceeded', text)
        self.assertIn('Last known stage:', text)

    async def test_expiring_a_worker_in_the_real_render_queue_reports_the_queue(self):
        self.register_render(worker_timeout=2)
        locks = importlib.import_module('modules.graphics3d.effectors.external_environment.render_lock')
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        with locks.render_lock():
            text, chunks = await self.answer('render_scene', scene=desk_input.attachment_reference, engine='CYCLES',
                                             resolution_x='64', resolution_y='48')
        self.assertFalse(chunks)
        self.assertIn('Timed out while waiting in the render queue', text)
        self.assertIn('Last known stage: waiting in the render queue', text)

    async def test_overall_tool_timeout_has_its_own_message(self):
        self.register_render()
        self.kernel.tools.set_module_timeout_overrides('graphics3d', {'render_scene': 1})
        locks = importlib.import_module('modules.graphics3d.effectors.external_environment.render_lock')
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        with locks.render_lock():
            text, chunks = await self.answer('render_scene', scene=desk_input.attachment_reference, engine='CYCLES',
                                             resolution_x='64', resolution_y='48')
        self.assertFalse(chunks)
        self.assertIn('overall time limit for render_scene expired', text)

    async def test_worker_failures_keep_the_last_stage_and_published_progress(self):
        live = importlib.import_module('modules.graphics3d.effectors.live')
        view = importlib.import_module('modules.graphics3d.tools.view')
        chunk = self.attach('desk', self.m3d.encode_m3d(self.scene()))
        params = {'engine': 'CYCLES', 'samples': 1, 'width': 128, 'height': 96}
        last = {'fraction': 0.25, 'unit': 'tiles', 'done': 2, 'total': 8}
        for cause, reason in (
            (RemoteTaskTimeoutError('timeout', last_mark=live.RENDER_FRAME), 'worker task timed out'),
            (RemoteWorkerDiedError('worker quit', exit_code=3, last_mark=live.RENDER_FRAME), 'exit code 3'),
        ):
            with self.subTest(reason=reason):
                error = EffectorExecutionError('worker failed')
                error.__cause__ = cause
                text = view.render_failure(chunk, params, error, last)
                self.assertIn(reason, text)
                self.assertIn('Last known stage: rendering the frame', text)
                self.assertIn('Last progress update: Rendering: 25% (tiles 2/8)', text)


class FilesStand(_ToolCalls):
    def masks(self):
        return __import__('modules.graphics3d.lib.micro3d_masks', fromlist=['container'])

    def placed(self, scene):
        """Сцена в осях масок, как её пишут тулы и фасад: коробка 2×1×0.2 на высоте 1 под контейнером."""
        masks = self.masks()
        cont = masks.container(scene)
        with scene.edit():
            box = scene.add_box(name='slab', width=2, height=1, depth=0.2, parent=cont)
        pose = masks.Pose(box)
        pose.location = (0.0, 0.0, 1.0)
        with scene.edit():
            pose.apply(scene)
        return scene

    async def test_scene_info_is_the_facade_text(self):
        scene = self.placed(self.m3d.Scene())
        desk_input = self.attach('desk', self.m3d.encode_m3d(scene))
        text, chunks = await self.answer('get_scene_info', scene=desk_input.attachment_reference)
        self.assertEqual(chunks, ())
        self.assertIn('slab', text)
        self.assertEqual(text.split('\n', 1)[1].strip(), self.masks().scene_text(scene).strip())
        short, _ = await self.answer('get_scene_info', scene=desk_input.attachment_reference, faces='false')
        self.assertLess(len(short), len(text))

    async def test_append_export_and_lookup_cover_all_roots(self):
        m = self.m3d
        src = m.Scene(unit=.001)
        group = src.add_empty(name='world', translation=(1, 2, 3))
        src.add_box(name='original', width=40, height=20, depth=12, parent=group)
        original = m.encode_m3d(src)
        chunk = self.attach('original', original)
        extra = m.Scene(unit=.001)
        extra.add_box(name='part', width=5, height=9, depth=7)
        sat = m.encode_sat(extra)
        extra_input = self.attach('extra', sat.files[sat.main], hint='model/x-sat', extension='sat')
        _, (merged,) = await self.answer('import_model', scene=chunk.attachment_reference, filepath=extra_input.attachment_reference,
                                        name='original', location='100,0,0')
        dst = await self.decoded(merged)
        self.assertEqual(self.world_centre(dst, 'original'), (1, 2, 3))
        names = [nd.name for nd in dst.iter_nodes()]
        self.assertEqual(names.count('original'), 1)
        self.assertIn('original.001', names)
        both_input = self.attach('both', bytes(await merged.read_all_async()))
        info, _ = await self.answer('get_object_info', scene=both_input.attachment_reference, object_name='original')
        self.assertIn('original', info)
        for fmt in ('sat', '3mf', 'stl'):
            text, (result,) = await self.answer('export_model', scene=both_input.attachment_reference, format=fmt)
            doc = m.FORMATS[fmt].decode(bytes(await result.read_all_async())).scene
            nodes = [nd for nd in doc.iter_nodes() if m.is_geometry(nd.payload)]
            self.assertAlmostEqual(sum(doc.measure(nd).volume for nd in nodes), 9915, places=2, msg=text)
        self.assertEqual(bytes(await chunk.read_all_async()), original)

    async def test_export_parameters_and_selection_refusals(self):
        m = self.m3d
        scene = m.Scene()
        scene.add_box(name='same')
        scene.add_box(name='same', translation=(5, 0, 0))
        scene.add_empty(name='empty')
        items_input = self.attach('items', m.encode_m3d(scene))
        for fmt in ('obj', 'stl', 'ply', '3mf'):
            text, files = await self.answer('export_model', scene=items_input.attachment_reference, format=fmt, object_name='empty')
            self.assertFalse(files)
            self.assertIn('no exportable', text)
        for args, why in ((dict(parameters='unit: inch'), 'unit'), (dict(object_name='same'), 'multiple')):
            text, files = await self.answer('export_model', scene=items_input.attachment_reference, format='stl', **args)
            self.assertFalse(files)
            self.assertIn(why, text)

    async def test_obj_mask_and_ply_polygon_profile(self):
        data = b'v 0 0 0\nv 2 0 0\nv 2 2 0\nv 0 2 0\ns 5\nf 1 2 3 4\n'
        quad_input = self.attach('quad', data, hint='model/obj', extension='obj')
        text, (scene,) = await self.answer('import_model', filepath=quad_input.attachment_reference, smoothing='mask')
        decoded = await self.decoded(scene)
        poly, = [nd.payload for nd in decoded.iter_nodes() if isinstance(nd.payload, self.m3d.PolyMesh)]
        self.assertEqual(list(poly.f_smoothing), [5], text)
        edited_input = self.attach('edited', bytes(await scene.read_all_async()))
        _, files = await self.answer('export_model', scene=edited_input.attachment_reference, format='obj', parameters='smoothing: mask')
        self.assertIn(b'\ns 5\n', bytes(await files[0].read_all_async()))
        for params, count in (('binary: false', 1), ('binary: false\ntriangles: true', 2)):
            text, (ply,) = await self.answer('export_model', scene=edited_input.attachment_reference, format='ply', parameters=params)
            decoded = self.m3d.decode_ply(bytes(await ply.read_all_async()))
            self.assertEqual(decoded.root.payload.face_count, count, text)

    async def test_scaled_file_preserves_physical_size_in_another_scene(self):
        m = self.m3d
        scene = self.placed(m.Scene(unit=.001))
        original, = [nd for nd in scene.iter_nodes() if m.is_geometry(nd.payload)]
        bounds = scene.measure(original).box
        board_input = self.attach('board', m.encode_m3d(scene))
        for fmt, mime in (('3mf', 'model/3mf'), ('glb', 'model/gltf-binary')):
            _, (exported,) = await self.answer('export_model', scene=board_input.attachment_reference, format=fmt)
            part_input = self.attach('part', bytes(await exported.read_all_async()), mime, fmt)
            _, (back,) = await self.answer('import_model', filepath=part_input.attachment_reference, name='copy')
            result = await self.decoded(back)
            solid, = [nd for nd in result.iter_nodes() if m.is_geometry(nd.payload)]
            report = result.measure(solid)
            for coords, expected in zip(report.box, bounds):
                for value, mm in zip(coords, expected):
                    self.assertAlmostEqual(value * result.unit * 1000, mm, places=5)
            self.assertAlmostEqual(report.volume * (result.unit * 1000)**3, .4, places=5)

    async def test_export_glb_and_import_it_back_keeps_the_pose(self):
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.placed(self.m3d.Scene())))
        text, (glb,) = await self.answer('export_model', scene=desk_input.attachment_reference, format='glb')
        self.assertEqual(glb.visible_name, 'desk.glb')
        self.assertIn('desk.glb', text)
        masks = self.masks()
        scene = self.placed(self.m3d.Scene())
        self.assertEqual(bytes(await glb.read_all_async()), masks.export_file(scene, 'glb', name='desk'),
                         'те же байты, что export_file фасада')
        desk_input = self.attach('desk', bytes(await glb.read_all_async()), 'model/gltf-binary', 'glb')
        text, (back,) = await self.answer('import_model', filepath=desk_input.attachment_reference, name='copy')
        self.assertEqual(back.visible_name, 'copy.m3d')
        decoded = await self.decoded(back)
        self.assertIsNotNone(masks.container(decoded, create=False))
        centre = self.world_centre(decoded, 'slab')
        for got, want in zip(centre, (0.0, 0.0, 1.0)):
            self.assertAlmostEqual(got, want, places=5, msg=centre)
        self.assertIn('copy', text)

    async def test_sat_export_and_explicit_import_preserve_the_report_and_scale(self):
        m = self.m3d
        src = m.Scene(unit=0.001)
        src.add_box(name='bracket', width=200, height=10, depth=30)
        src.add_plane(name='floor')
        studio_input = self.attach('studio', m.encode_m3d(src))
        text, (sat,) = await self.answer('export_model', scene=studio_input.attachment_reference, format='sat', name='exchange')
        self.assertEqual(sat.visible_name, 'exchange.sat')
        self.assertEqual(sat.type_hint, 'model/x-sat')
        self.assertIn('SAT body bracket', text)
        self.assertIn('skipped: floor', text)
        data = bytes(await sat.read_all_async())
        exchange_input = self.attach('exchange', data, hint='application/octet-stream', extension='sat')
        text, (new,) = await self.answer('import_model', filepath=exchange_input.attachment_reference, name='part')
        self.assertIn('SAT body #0', text)
        scene = await self.decoded(new)
        body, = [node for node in scene.iter_nodes() if isinstance(node.payload, m.CADBody)]
        self.assertTrue(scene.measure(body).closed)
        self.assertAlmostEqual(scene.measure(body).volume * (scene.unit * 1000) ** 3, 60000, places=2)

        target = m.Scene(unit=0.01)
        target.add_box(name='existing')
        assembly_input = self.attach('assembly', m.encode_m3d(target))
        text, (merged,) = await self.answer('import_model', filepath=exchange_input.attachment_reference, scene=assembly_input.attachment_reference, name='part',
                                           location='[3, 0, 0]')
        scene = await self.decoded(merged)
        body, = [node for node in scene.iter_nodes() if isinstance(node.payload, m.CADBody)]
        self.assertEqual(scene.unit, 0.01)
        self.assertAlmostEqual(self.world_centre(scene, body.name)[0], 3)
        self.assertAlmostEqual(scene.measure(body).volume, 60, places=3)
        self.assertTrue(any(node.name == 'existing' for node in scene.iter_nodes()))
        self.assertTrue(merged.meta.find_visible('graphics3d.scene_revision')[1])

        text, (selection,) = await self.answer('export_model', scene=studio_input.attachment_reference, format='sat', object_name='bracket')
        self.assertEqual(selection.visible_name, 'studio.sat')
        self.assertNotIn('floor', text)
        text, chunks = await self.answer('export_model', scene=studio_input.attachment_reference, format='sat', object_name='floor')
        self.assertEqual(chunks, ())
        self.assertIn('no representable solid bodies', text)
        text, chunks = await self.answer('get_scene_info', scene=exchange_input.attachment_reference)
        self.assertEqual(chunks, ())
        self.assertIn('import_model', text)

    async def test_sat_by_path_and_unsupported_version(self):
        data = self.encoded('sat')
        path = os.path.join(self.tmp_dir('sat_source'), 'incoming.bin')
        with open(path, 'wb') as handle:
            handle.write(data.replace(b'700 ', b'800 ', 1).replace(b'@7 micro3d @7 SAT 7.0 @0 ',
                                                                    b'7 micro3d 7 SAT 7.0 0 ', 1))
        text, chunks = await self.answer('import_model', filepath=path)
        self.assertEqual(chunks, ())
        self.assertIn('SAT version 800', text)
        with open(path, 'wb') as handle:
            handle.write(data)
        text, (imported,) = await self.answer('import_model', filepath=path)
        self.assertEqual(imported.visible_name, 'incoming.m3d')
        self.assertIn('SAT body', text)

    async def test_export_glb_reports_a_surface_texture_fallback(self):
        scene = self.placed(self.m3d.Scene())
        slab = next(node for node in scene.iter_nodes() if node.name == 'slab')
        texture = self.m3d.Gradient(mapping=self.m3d.PlanarMap(space='object'))
        with scene.edit():
            scene.set_material(slab, self.m3d.StandardMaterial('paint', base_color=texture))
        desk_input = self.attach('desk', self.m3d.encode_m3d(scene))
        text, (glb,) = await self.answer('export_model', scene=desk_input.attachment_reference, format='glb')
        self.assertTrue(bytes(await glb.read_all_async()).startswith(b'glTF'))
        self.assertIn('paint_base', text)
        self.assertIn('PlanarMap', text)
        self.assertIn('constant base color', text)

    def world_centre(self, scene, name):
        """Центр габарита узла в мире сцены — вне рендера это оси масок (поворот контейнера единичный)."""
        for node in scene.iter_nodes():
            if node.name == name:
                low, high = scene.world_aabb(node)
                return tuple((a + b) / 2 for a, b in zip(low, high))
        raise AssertionError(f'no node {name}')

    async def test_import_into_an_existing_scene_with_a_pose(self):
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.placed(self.m3d.Scene())))
        part_input = self.attach('part', self.encoded('stl'), 'model/stl', 'stl')
        text, (scene,) = await self.answer('import_model', filepath=part_input.attachment_reference, scene=desk_input.attachment_reference, name='leg',
                                           location='[3, 0, 0]')
        self.assertTrue(scene.visible_name.startswith('desk'), scene.visible_name)
        self.assertEqual(scene.meta.find_visible('graphics3d.scene_revision'), (True, True))
        decoded = await self.decoded(scene)
        names = {node.name for node in self.masks().mask_nodes(decoded)}
        self.assertIn('slab', names)
        self.assertTrue(any(name.startswith('leg') for name in names), names)

    async def test_export_gltf_gives_the_main_file_and_neighbours(self):
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.placed(self.m3d.Scene())))
        text, *files = await self.answer('export_model', scene=desk_input.attachment_reference, format='gltf', name='table')
        files = files[0]
        self.assertEqual(files[0].visible_name, 'table.gltf')
        self.assertTrue(any(part.visible_name == 'table.bin' for part in files[1:]), [p.visible_name for p in files])

    async def test_import_gltf_by_path_takes_its_neighbours(self):
        folder = self.tmp_dir('gltf')
        written = self.masks().export_file(self.placed(self.m3d.Scene()), 'gltf', name='kit')
        for name, data in written.files.items():
            with open(os.path.join(folder, name), 'wb') as handle:
                handle.write(data)
        text, (scene,) = await self.answer('import_model', filepath=os.path.join(folder, written.main))
        decoded = await self.decoded(scene)
        centre = self.world_centre(decoded, 'slab')          # геометрия есть только с прочитанным .bin
        for got, want in zip(centre, (0.0, 0.0, 1.0)):
            self.assertAlmostEqual(got, want, places=5, msg=(centre, text))

    async def test_import_obj_by_path_takes_its_material_library(self):
        folder = self.tmp_dir('obj')
        scene = self.placed(self.m3d.Scene())
        with scene.edit():
            scene.set_material(next(node for node in scene.iter_nodes() if node.name == 'slab'),
                               self.m3d.StandardMaterial(base_color=(0.8, 0.2, 0.1)))
        written = self.masks().export_file(scene, 'obj', name='kit')
        self.assertIn('kit.mtl', written.files)
        for name, data in written.files.items():
            with open(os.path.join(folder, name), 'wb') as handle:
                handle.write(data)
        text, (scene,) = await self.answer('import_model', filepath=os.path.join(folder, written.main))
        self.assertNotIn('skipped', text, 'библиотека материалов прочитана, не пропущена')
        self.assertIn('kit.obj', text, 'имя файла по пути — в ответе')
        alone = self.tmp_dir('obj_alone')
        with open(os.path.join(alone, written.main), 'wb') as handle:
            handle.write(written.files[written.main])
        text, (scene,) = await self.answer('import_model', filepath=os.path.join(alone, written.main))
        self.assertIn('skipped', text, 'без соседа — пропуск словами кодека')

    async def test_format_refusals(self):
        desk_input = self.attach('desk', self.m3d.encode_m3d(self.placed(self.m3d.Scene())))
        for fmt, expected in (('step', 'STEP'), ('fbx', 'glb'), ('3ds', 'unknown file type'), ('xyz', 'unknown')):
            with self.subTest(fmt=fmt):
                text, chunks = await self.answer('export_model', scene=desk_input.attachment_reference, format=fmt)
                self.assertEqual(chunks, ())
                self.assertIn(expected, text)
        text, chunks = await self.answer('export_model', scene=desk_input.attachment_reference, format='glb', parameters='colour: red')
        self.assertEqual(chunks, ())
        self.assertIn('parameters', text)
        text, chunks = await self.answer('import_model', filepath=desk_input.attachment_reference)
        self.assertEqual(chunks, ())
        self.assertIn('.m3d', text)

    def test_neighbour_references_stay_inside_the_folder(self):
        files = __import__('modules.graphics3d.tools.files', fromlist=['_safe'])
        self.assertEqual(files._safe('tex/a%20b.png'), 'tex/a b.png')
        for bad in ('../secret.bin', '/etc/passwd', 'C:\\x.bin', 'a/../../b.bin', '..'):
            self.assertIsNone(files._safe(bad), bad)
