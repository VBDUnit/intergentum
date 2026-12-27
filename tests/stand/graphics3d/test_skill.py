# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поставка CAD-навыка, его анонс и выдача прав специалисту по 3D."""
import ast
import importlib
import math
import shutil
import struct
from pathlib import Path

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.message import Message
from tests._support.waiting import CHILD_DEADLINE
from tests.contract.kernel.tools_manager._support import A
from tests.stand.skills._support import COPIES, SkillsStandCase, as_module

SKILL = 'threed-cad'


class CadSkillStand(SkillsStandCase):
    COPIES = COPIES + ('graphics3d', 'basic_tools', 'typhon_light', 'typhon_heavy', 'safe_shell', 'forwarding', 'images')
    TABLE = {name: {'critical': True} for name in COPIES}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        heavy = importlib.import_module('modules.typhon_heavy.state')
        self.assertTrue(await self.wait_for(lambda: heavy.CATALOG is not None, seconds=60))

    async def call_from_feed(self, agent, tool, **arguments):
        with as_module('tester'):
            text = self.kernel.kernel_generate_tool_call_text_atomic(tool, tuple(arguments.items()))
            request = self.acts.kernel_add_message_atomic(agent, Message((TextChunk(text),), author=agent))

        def answer():
            messages = self.acts.kernel_get_feed_snapshot_non_atomic(agent).messages
            index = next(i for i, message in enumerate(messages) if message.id == request)
            if index + 1 < len(messages):
                slot = messages[index + 1]
                if slot.chunks and any(key.name == 'answer' and value for key, value in slot.meta):
                    return slot
            return None

        self.assertTrue(await self.wait_for(answer, CHILD_DEADLINE), tool)
        return answer()

    async def test_stock_artist_receives_snapshots_without_preview_or_intermediate_files(self):
        self.allow_loud('roles.grouping_overflow')
        self.register(self.kernel, 'finish_task', arguments=(A('answer'), A('attachments', 'chunks', optional=True)))
        artist = self.agent()
        await self.call_module_async('roles', 'roles_set', artist, 'graphics3d.artist')
        for name in ('threed-modeling', 'images-basics', 'files'):
            loaded = await self.call_from_feed(artist, 'load_skill', skill_name=name)
            self.assertIn(f'Skill {name} loaded.', loaded.chunks[0].text)
        m = importlib.import_module('modules.graphics3d.lib.micro3d')
        path = Path(self.workspace, 'temp', 'model.py')
        path.parent.mkdir(exist_ok=True)
        script = '''from PIL import Image
import bpy
import cadquery as cq
s = bpy.context.scene
s.render.engine = "BLENDER_WORKBENCH"
s.render.resolution_x = 48
s.render.resolution_y = 32
s.render.resolution_percentage = 100
face = cq.Workplane("XY").box(1,2,3).faces(">Z").val()
photo = Image.new("RGB",(2,1),(4,77,32))
print("LOCAL-PREVIEW", s)
bpy.ops.render.render()
publish_result(s, face, bpy.data.images["Render Result"], photo, sep="", end="")
'''
        path.write_text(script, encoding='utf-8')
        seen = set()
        for tool, args in [('run_python_file', {'path': 'temp/model.py'}), ('run_python', {'script': script})]:
            answer = await self.call_from_feed(artist, tool, packages='ThreeD; Pillow', **args)
            text = ''.join(c.text for c in answer.chunks if isinstance(c, TextChunk))
            self.assertNotIn('LOCAL-PREVIEW', text)
            self.assertIn('argument 2, Shape', text)
            items = list(answer.chunks)
            i = next(i for i, c in enumerate(items) if 'argument 2, Shape' in getattr(c, 'text', ''))
            model, frame = items[i-1], items[i+1]
            self.assertEqual(model.type_hint, 'model/x-m3d')
            self.assertEqual(frame.type_hint, 'image/png')
            self.assertTrue(m.decode_m3d(bytes(await model.read_all_async())).scene.root.children)
            self.assertEqual(m.decode_image(bytes(await frame.read_all_async())).width, 48)
            # У Pillow своя политика выдачи. Если она разрешает PNG, это своя картинка.
            files = [c for c in items if isinstance(c, BinaryChunk)]
            self.assertEqual(files[:2], [model, frame])
            if len(files) > 2:
                self.assertEqual(len(files), 3)
                self.assertEqual(m.decode_image(bytes(await files[2].read_all_async())).width, 2)
            else:
                self.assertIn('PIL.Image', text)
            for c in files:
                self.assertNotIn(c.id, seen)
                seen.add(c.id)
        self.assertEqual(list(path.parent.iterdir()), [path])


    async def test_artist_runs_boolean_file_and_sees_incomplete_exchange(self):
        from modules.graphics3d.lib import micro3d

        self.allow_loud('roles.grouping_overflow')
        self.register(self.kernel, 'finish_task', arguments=(A('answer'), A('attachments', 'chunks', optional=True)))
        self.register(self.kernel, 'set_my_name', arguments=(A('text'),))
        await self.wait_skill(SKILL)
        worker = self.agent()
        await self.call_module_async('roles', 'roles_set', worker, 'graphics3d.artist')
        await self.call_from_feed(worker, 'load_skill', skill_name='files')
        await self.call_from_feed(worker, 'load_skill', skill_name=SKILL)
        sat = Path(self.workspace, 'pieces.sat')
        path = Path(self.workspace, 'measure.py')
        path.write_text(f"""import cadquery as cq
def pair():
    stock = cq.Workplane("XY").box(40, 30, 10)
    vertical = cq.Workplane("XY").circle(3).extrude(6, both=True)
    horizontal = cq.Workplane("XZ").circle(2).extrude(16, both=True)
    return stock.cut(vertical), horizontal
a, b = pair()
publish_result(cq.exporters.export(b.cut(a), {str(sat)!r}))
a, b = pair()
piece = a.intersect(b)
publish_result("measured", piece.val().isValid(), round(piece.val().Volume()))
try:
    cq.exporters.export(piece, {str(sat)!r})
except ValueError as error:
    publish_result("refused", str(error))
publish_result("retained", round(piece.val().Volume()))
""", encoding='utf-8')
        answer = await self.call_from_feed(worker, 'run_python_file', path=str(path), packages='ThreeD',
                                           paths=f'{self.workspace} rw')
        result = '\n'.join(c.text for c in answer.chunks if isinstance(c, TextChunk))
        # Unequal radii give a nonconic section. Integrate the axial
        # material length of the horizontal bore on transverse strips.
        strips = 2048
        ys = ((i+.5)*4/strips-2 for i in range(strips))
        volume = round(sum((30 - 2*math.sqrt(9-y*y))*2*math.sqrt(4-y*y) for y in ys)*4/strips)
        for marker in ('Partial SAT export', f'measured True {volume}', 'refused SAT_NO_BODIES', f'retained {volume}'):
            self.assertIn(marker, result)
        refusal = result.split('refused SAT_NO_BODIES', 1)[1]
        self.assertIn('CylinderSection', refusal)
        self.assertIn('.m3d', refusal)
        self.assertEqual(len(micro3d.decode_sat(sat.read_bytes()).root.children), 2)

    async def test_stock_artist_loads_and_uses_the_cad_skill(self):
        await self.wait_skill(SKILL)
        skill = self.catalog().find(SKILL)
        self.assertEqual(skill.module, 'graphics3d')
        self.assertIn('dimensioned parts', skill.description)
        self.assertIn('SAT 7.0', skill.description)
        draft = Path(self.workspace) / SKILL
        shutil.copytree(skill.folder, draft)
        result = await self.tool(self.agent(), 'check_skill', (('path', str(draft)),))
        self.assertIn('No problems found', result.text)

        # Оценка токенов бутафорским инференсом превышает бюджет роли и без CAD-навыка.
        self.allow_loud('roles.grouping_overflow')
        # Эти тулы нужны для сборки штатной роли, но стенд не загружает их модули.
        self.register(self.kernel, 'finish_task', arguments=(A('answer'), A('attachments', 'chunks', optional=True)))
        self.register(self.kernel, 'set_my_name', arguments=(A('text'),))
        worker = self.agent()
        await self.call_module_async('roles', 'roles_set', worker, 'graphics3d.artist')
        feeds = self.acts.kernel_get_feed_snapshot_non_atomic(worker).messages
        rights = [chunk.text for message in feeds if any(key.name == 'type' and value == 'tool'
                                                          for key, value in message.meta)
                  for chunk in message.chunks if isinstance(chunk, TextChunk)]
        self.assertTrue(any(SKILL in right and 'dimensioned parts' in right for right in rights))
        self.assertFalse(self.allowed(worker, 'cad_create_part', {'scene': 'plate.m3d'}))

        answer = await self.call_from_feed(worker, 'load_skill', skill_name=SKILL)
        text = ''.join(chunk.text for chunk in answer.chunks if isinstance(chunk, TextChunk))
        self.assertIn(f'Skill {SKILL} loaded.', text)
        self.assertIn('## Chamfers and cuts', text)
        self.assertNotIn('tool-grants', text)
        names = {grant.tool for grant in self.grants_of(worker) if not grant.deny}
        self.assertTrue({'cad_create_part', 'cad_sketch', 'cad_extrude', 'cad_hole'} <= names)
        self.assertFalse(self.allowed(worker, 'create_object', {'scene': 'plate.m3d', 'type': 'CUBE'}))

        reference_path = str(Path(skill.folder) / 'references' / 'inputs.md')
        context = 'arc entity fields for cad_sketch and line syntax'
        for args in ({'path': reference_path}, {'path': reference_path, 'context': context}):
            reference = await self.call_from_feed(worker, 'read_file', **args)
            text = ''.join(chunk.text for chunk in reference.chunks if isinstance(chunk, TextChunk))
            self.assertIn('## Specify the bevel in a section', text)
            self.assertIn('## Read a Boolean refusal', text)
        for args in ({'path': reference_path, 'context': 'a' * 1993},
                     {'path': str(Path(skill.folder).parent / 'other.md'), 'context': context}):
            refusal = await self.call_from_feed(worker, 'read_file', **args)
            self.assertIn('Argument check', ''.join(c.text for c in refusal.chunks if isinstance(c, TextChunk)))

        await self.call_from_feed(worker, 'load_skill', skill_name='images-vector')
        started = await self.call_from_feed(worker, 'scene_new', name='plate', unit='0.001')
        scene, = [chunk for chunk in started.chunks if isinstance(chunk, BinaryChunk)]
        steps = (
            ('cad_create_part', dict(name='plate')),
            ('cad_sketch', dict(part='plate', name='outline', plane='XY',
                                entities='- type: rect\n  center: [0, 0]\n  width: 30\n  height: 20')),
            ('cad_extrude', dict(part='plate', sketch='outline', depth='6', name='base')),
            ('cad_hole', dict(part='plate', face='base.end', points='-8 0\n8 0', diameter='4',
                              countersink='8 90', name='fasteners')),
        )
        for tool, arguments in steps:
            answer = await self.call_from_feed(worker, tool, scene=scene.attachment_reference, **arguments)
            files = [chunk for chunk in answer.chunks if isinstance(chunk, BinaryChunk)]
            self.assertEqual(len(files), 2 if tool == 'cad_sketch' else 1, answer.chunks)
            if tool == 'cad_sketch':
                sketch, = [c for c in files if c.visible_name.endswith('.svg')]
                rendered = await self.call_from_feed(worker, 'image_render_vector',
                                                     image=sketch.attachment_reference, size='320x240')
                self.assertTrue(any(isinstance(c, BinaryChunk) and c.type_hint == 'image/png'
                                    for c in rendered.chunks), rendered.chunks)
            scene, = [chunk for chunk in files if chunk.visible_name.endswith('.m3d')]
        micro3d = importlib.import_module('modules.graphics3d.lib.micro3d')
        restored = micro3d.decode_m3d(bytes(await scene.read_all_async())).scene
        plate = next(node for node in restored.iter_nodes() if node.name == 'plate')
        measure = restored.measure(plate)
        self.assertTrue(measure.closed)
        self.assertAlmostEqual(measure.volume, 3600 - 2 * (24 + 32 / 3) * math.pi, delta=2)

        preview = await self.call_from_feed(worker, 'get_viewport_screenshot', scene=scene.attachment_reference,
                                            views='sides', level='SURFACE', markup='true', max_size='320')
        frame, = [chunk for chunk in preview.chunks if isinstance(chunk, BinaryChunk)]
        self.assertEqual(frame.type_hint, 'image/bgra8')
        self.assertTrue(frame.meta.find_visible('images.raw')[0])
        self.assertTrue(frame.meta.find_visible('graphics3d.manifest')[1])

        exported = await self.call_from_feed(worker, 'export_model', scene=scene.attachment_reference,
                                             object_name='plate', format='stl')
        self.assertTrue(any(isinstance(chunk, BinaryChunk) and chunk.visible_name.endswith('.stl')
                            for chunk in exported.chunks), exported.chunks)

        exported = await self.call_from_feed(worker, 'export_model', scene=scene.attachment_reference,
                                             object_name='plate', format='sat', name='exchange')
        sat, = [chunk for chunk in exported.chunks if isinstance(chunk, BinaryChunk)]
        self.assertEqual(sat.visible_name, 'exchange.sat')
        self.assertEqual(sat.type_hint, 'model/x-sat')
        self.assertFalse(self.allowed(worker, 'import_model', {'filepath': sat.attachment_reference}))

        await self.wait_skill('threed-modeling')
        await self.call_from_feed(worker, 'load_skill', skill_name='threed-modeling')
        imported = await self.call_from_feed(worker, 'import_model', filepath=sat.attachment_reference)
        m3d, = [chunk for chunk in imported.chunks if isinstance(chunk, BinaryChunk)]
        reloaded = micro3d.decode_m3d(bytes(await m3d.read_all_async())).scene
        body, = [node for node in reloaded.iter_nodes() if isinstance(node.payload, micro3d.CADBody)]
        self.assertTrue(reloaded.measure(body).closed)
        self.assertEqual(sum(isinstance(face.surface, micro3d.ConeSurface)
                             for face in body.payload.body().brep.faces()), 2)

    async def test_artist_receives_mixed_shots_in_one_answer(self):
        await self.wait_skill('threed-rendering')
        self.allow_loud('roles.grouping_overflow')
        self.register(self.kernel, 'finish_task', arguments=(A('answer'), A('attachments', 'chunks', optional=True)))
        self.register(self.kernel, 'set_my_name', arguments=(A('text'),))
        worker = self.agent()
        await self.call_module_async('roles', 'roles_set', worker, 'graphics3d.artist')
        await self.call_from_feed(worker, 'load_skill', skill_name='threed-rendering')

        micro3d = importlib.import_module('modules.graphics3d.lib.micro3d')
        masks = importlib.import_module('modules.graphics3d.lib.micro3d_masks')
        scene = micro3d.Scene()
        world = masks.container(scene, create=True)
        scene.add_box(parent=world)
        scene.add_camera(name='Cam', parent=world, translation=(0, 0, 5))
        scene.add_camera(name='Detail, close', parent=world, translation=(0, 0, 3))
        scene.add_light(micro3d.AreaLight(intensity=12.0), name='area', parent=world,
                        translation=(2, 2, 4), target=(0, 0, 0))
        with as_module('tester'):
            chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(micro3d.encode_m3d(scene),
                                                                            type_hint='model/x-m3d', extension='m3d')
            self.acts.kernel_add_message_atomic(worker, Message((chunk,), author=worker))
        answer = await self.call_from_feed(worker, 'render_scene', scene=chunk.attachment_reference, engine='WORKBENCH',
                                          camera='"Detail, close", Cam', views='quad',
                                          resolution_x='64', resolution_y='40')
        frames = [chunk for chunk in answer.chunks if isinstance(chunk, BinaryChunk)]
        self.assertEqual(len(frames), 6, answer.chunks)
        labels = [frame.meta.find_visible('graphics3d.shot')[1]['label'] for frame in frames]
        self.assertEqual(labels, ['camera Detail, close', 'camera Cam', 'front', 'right', 'top', 'iso'])
        text = '\n'.join(chunk.text for chunk in answer.chunks if isinstance(chunk, TextChunk))
        self.assertIn('Completed frames: 6', text)
        for frame in frames:
            self.assertEqual(struct.unpack_from('>II', await frame.read_all_async(), 16), (64, 40))

        async def seeded_frame(seed):
            rendered = await self.call_from_feed(worker, 'render_scene', scene=chunk.attachment_reference,
                                                 engine='CYCLES', samples='1', camera='Cam',
                                                 resolution_x='32', resolution_y='24', seed=str(seed))
            image, = [part for part in rendered.chunks if isinstance(part, BinaryChunk)]
            self.assertIn(f'Sampling seed: {seed}.', rendered.chunks[0].text)
            return bytes(await image.read_all_async())

        seeded = await seeded_frame(17)
        self.assertEqual(seeded, await seeded_frame(17))
        self.assertNotEqual(seeded, await seeded_frame(18))

    async def test_artist_measures_a_finished_shot(self):
        for name in ('threed-lighting', 'images-color-diagnostics'):
            await self.wait_skill(name)
        self.allow_loud('roles.grouping_overflow')
        self.register(self.kernel, 'finish_task', arguments=(A('answer'), A('attachments', 'chunks', optional=True)))
        self.register(self.kernel, 'set_my_name', arguments=(A('text'),))
        worker = self.agent()
        await self.call_module_async('roles', 'roles_set', worker, 'graphics3d.artist')
        for name in ('threed-lighting', 'images-color-diagnostics'):
            loaded = await self.call_from_feed(worker, 'load_skill', skill_name=name)
            self.assertIn(f'Skill {name} loaded.', loaded.chunks[0].text)
        lib = importlib.import_module('modules.images.lib.microimg')
        pixels = lib.make_frame(4, 1, 'bgr8', bytes((90, 110, 255)) * 4)
        with as_module('tester'):
            png = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                lib.encode_png(pixels), type_hint='image/png', extension='png')
            self.acts.kernel_add_message_atomic(worker, Message((png,), author=worker))
        measured = await self.call_from_feed(worker, 'image_color_diagnostics', image=png.attachment_reference,
                                             rect='2x1+1+0', sampling='full')
        self.assertIn('255: 100% (2)', ''.join(c.text for c in measured.chunks if isinstance(c, TextChunk)))

        await self.call_from_feed(worker, 'load_skill', skill_name='threed-rendering')
        micro3d = importlib.import_module('modules.graphics3d.lib.micro3d')
        masks = importlib.import_module('modules.graphics3d.lib.micro3d_masks')
        histograms = []
        for energy in (1.0, 60.0):
            scene = micro3d.Scene()
            world = masks.container(scene, create=True)
            scene.add_box(parent=world)
            scene.add_camera(name='Cam', parent=world, translation=(0, 0, 5))
            scene.add_light(micro3d.AreaLight(intensity=energy), name='area', parent=world,
                            translation=(2, 2, 4), target=(0, 0, 0))
            with as_module('tester'):
                source = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
                    micro3d.encode_m3d(scene), type_hint='model/x-m3d', extension='m3d')
                self.acts.kernel_add_message_atomic(worker, Message((source,), author=worker))
            result = await self.call_from_feed(worker, 'render_scene', scene=source.attachment_reference,
                                               engine='CYCLES', samples='2', camera='Cam', seed='17',
                                               resolution_x='32', resolution_y='24')
            frame, = [c for c in result.chunks if isinstance(c, BinaryChunk)]
            chart = await self.call_from_feed(worker, 'image_histogram', image=frame.attachment_reference,
                                              rect='8x8+12+8', sampling='full')
            images = [c for c in chart.chunks if isinstance(c, BinaryChunk)]
            self.assertEqual(len(images), 1, chart.chunks)
            histograms.append(bytes(await images[0].read_all_async()))
        self.assertNotEqual(*histograms)

    async def test_artist_repairs_one_script_and_renders_the_saved_look(self):
        names = ('files', 'threed-rendering', 'threed-looking', 'images-color-diagnostics')
        for name in names:
            await self.wait_skill(name)
        self.allow_loud('roles.grouping_overflow')
        self.register(self.kernel, 'finish_task', arguments=(A('answer'), A('attachments', 'chunks', optional=True)))
        artist = self.agent()
        await self.call_module_async('roles', 'roles_set', artist, 'graphics3d.artist')
        for name in names:
            loaded = await self.call_from_feed(artist, 'load_skill', skill_name=name)
            self.assertIn(f'Skill {name} loaded.', loaded.chunks[0].text)

        micro3d = importlib.import_module('modules.graphics3d.lib.micro3d')
        scene = micro3d.Scene(up='Z')
        scene.add_box(name='Subject', material=micro3d.StandardMaterial('Finish', roughness=0.35))
        scene.add_camera(name='Review', translation=(0, 0, 5))
        before = Path(self.workspace, 'baseline.m3d')
        before.write_bytes(micro3d.encode_m3d(scene))
        path = str(Path(self.workspace, 'lighting.py'))
        destination = Path(self.workspace, 'lighting.m3d')
        script = '''import bpy
m3d.load(source, replace=True)
scene = bpy.context.scene
scene.view_settings.auto_exposure = False
scene.view_settings.exposure = "half a stop"
world = bpy.data.worlds.new("Stage")
scene.world = world
world.use_nodes = True
bg = world.node_tree.nodes["Background"]
assert bg.type == "BACKGROUND"
bg.inputs[0].default_value = (0.25, 0.1, 0.08, 1)
m3d.set_postprocess([dict(effect="saturation", s=0.5)])
m3d.save(destination)
publish_result("saved look")
'''
        await self.call_from_feed(artist, 'write_file', path=path, text=script)
        args = dict(path=path, packages='ThreeD', inputs=f'source: {before}\ndestination: {destination}',
                    paths=f'{self.workspace} rw')
        refused = await self.call_from_feed(artist, 'run_python_file', **args)
        self.assertIn('exposure must be a number', refused.chunks[0].text)
        self.assertFalse(destination.exists())
        line = 'scene.view_settings.exposure = "half a stop"'
        excerpt = await self.call_from_feed(artist, 'read_file_lines', path=path, from_line='5', to_line='5')
        self.assertIn(line, excerpt.chunks[0].text)
        diff = f'<<<<<<< SEARCH\n{line}\n=======\nscene.view_settings.exposure = 0.5\n>>>>>>> REPLACE'
        await self.call_from_feed(artist, 'apply_diff', path=path, diff=diff)
        saved = await self.call_from_feed(artist, 'run_python_file', **args)
        text = '\n'.join(c.text for c in saved.chunks if isinstance(c, TextChunk))
        self.assertIn('saved look', text)

        restored = micro3d.decode_m3d(destination.read_bytes()).scene
        self.assertEqual(restored.exposure_compensation, 0.5)
        self.assertEqual(restored.postprocess[0].s, 0.5)
        self.assertAlmostEqual(restored.environment.constant[0], 0.25)
        subject, = [node for node in restored.iter_nodes() if node.name == 'Subject']
        self.assertEqual(subject.material.effective_params()['roughness'], 0.35)
        view = dict(scene=str(destination), camera='Review', resolution_x='96', resolution_y='64')
        preview = await self.call_from_feed(artist, 'get_viewport_screenshot', **view,
                                            markup='false', hardware='false', level='OBJECT', max_size='96')
        raw, = [c for c in preview.chunks if isinstance(c, BinaryChunk)]
        self.assertEqual(raw.type_hint, 'image/bgra8')
        rendered = await self.call_from_feed(artist, 'render_scene', **view, engine='RAYCAST')
        png, = [c for c in rendered.chunks if isinstance(c, BinaryChunk)]
        measured = await self.call_from_feed(artist, 'image_color_diagnostics', image=f'{png.id}.{png.extension}',
                                             rect='8x8+32+24', sampling='full')
        self.assertIn('64', measured.chunks[0].text)

    async def test_artist_font_file_and_bundled_fallback(self):
        from modules.graphics3d.lib import micro3d
        skill = 'threed-modeling'
        await self.wait_skill(skill)
        self.allow_loud('roles.grouping_overflow')
        self.register(self.kernel, 'finish_task', arguments=(A('answer'), A('attachments', 'chunks', optional=True)))
        self.register(self.kernel, 'set_my_name', arguments=(A('text'),))
        worker = self.agent()
        await self.call_module_async('roles', 'roles_set', worker, 'graphics3d.artist')
        await self.call_from_feed(worker, 'load_skill', skill_name=skill)
        folder = Path(self.catalog().find(skill).folder) / 'scripts'
        work = Path(self.workspace)
        seed = 'extrude_editable_cyrillic_lettering'
        example = 'load_font_file_with_fallback'

        async def run(stem, **inputs):
            bindings = {'destination': work, **inputs}
            result = await self.call_from_feed(worker, 'run_python', packages='ThreeD',
                                               script=(folder / (stem + '.py')).read_text(encoding='utf-8'),
                                               inputs='\n'.join(f'{k}: {v}' for k, v in bindings.items()),
                                               paths=f'{work} rw')
            return '\n'.join(c.text for c in result.chunks if isinstance(c, TextChunk))

        await run(seed)
        source = work / (seed + '.m3d')
        path = work / 'lettering.otf'
        output = work / (example + '.m3d')
        original = micro3d.Scene().fonts.face_bytes('sans', 'r')
        for case, data in [('loaded', original), ('damaged', b'invalid font data'), ('missing', None)]:
            with self.subTest(case=case):
                if data is None:
                    path.unlink()
                else:
                    path.write_bytes(data)
                answer = await run(example, source=source, font_path=path)
                self.assertIn('Applied font:', answer)
                restored = micro3d.decode_m3d(output.read_bytes()).scene
                obj = next(n for n in restored.iter_nodes() if n.name == 'Raised lettering')
                self.assertEqual(obj.payload.text, 'ОБЪЁМ')
                self.assertGreater(restored.measure(obj).volume, 0)
                if case == 'loaded':
                    self.assertNotIn('Could not load', answer)
                    self.assertNotIn(obj.payload.family, ('sans', 'serif'))
                    self.assertEqual(restored.fonts.persist_args()['sources'][0][2], original)
                else:
                    self.assertIn('Could not load', answer)
                    self.assertEqual(obj.payload.family, 'serif')
                    self.assertFalse(restored.fonts.persist_args()['sources'])
                output.unlink()

        probe = """import bpy
bpy.ops.object.text_add()
label = bpy.context.object
label.data.font = bpy.data.fonts["serif"]
try:
    label.m3d_params.set(family="Absent Family 707F1")
except ValueError:
    publish_result("kept", label.data.font.name)
try:
    chosen = bpy.data.fonts["Absent Family 707F1"]
except ValueError:
    chosen = bpy.data.fonts["sans"]
label.data.font = chosen
publish_result("applied", label.data.font.name)
"""
        result = await self.call_from_feed(worker, 'run_python', packages='ThreeD', script=probe)
        answer = '\n'.join(c.text for c in result.chunks if isinstance(c, TextChunk))
        self.assertIn('kept serif', answer)
        self.assertIn('applied sans', answer)

    async def test_light_example_at_a_transformed_target_in_metres_and_millimetres(self):
        from kernel.lib import yaml
        from modules.files.tools.textfile import NUMBER_ARROW
        from modules.graphics3d.lib.micro3d import decode_m3d
        from modules.graphics3d.lib.micro3d_masks.blender import LightData

        self.allow_loud('roles.grouping_overflow')
        self.register(self.kernel, 'finish_task', arguments=(A('answer'), A('attachments', 'chunks', optional=True)))
        self.register(self.kernel, 'set_my_name', arguments=(A('text'),))
        worker = self.agent()
        await self.call_module_async('roles', 'roles_set', worker, 'graphics3d.artist')
        await self.wait_skill('threed-lighting')
        await self.call_from_feed(worker, 'load_skill', skill_name='files')
        await self.call_from_feed(worker, 'load_skill', skill_name='threed-lighting')
        folder = Path(self.catalog().find('threed-lighting').folder)
        workspace = Path(self.workspace)
        example = workspace / 'fill.py'
        shutil.copyfile(folder / 'scripts/fill_a_shadow_without_flattening.py', example)

        # Execute the calculation printed in the reference through the 3D artist role.
        response = await self.call_from_feed(worker, 'read_file', path=str(folder / 'references/power-and-colour.md'))
        displayed = '\n'.join(c.text for c in response.chunks if isinstance(c, TextChunk))
        reference = '\n'.join(line.split(NUMBER_ARROW, 1)[-1] for line in displayed.splitlines())
        self.assertIn('```yaml\n', reference)
        call = yaml.load(reference.split('```yaml\n', 1)[1].split('```', 1)[0])
        answer = await self.call_from_feed(worker, call['tool'], inputs=call['inputs'], expression=call['expression'])
        self.assertIn('side_m=0.30 key_W=9.00 fill_W=2.25', ''.join(c.text for c in answer.chunks if isinstance(c, TextChunk)))

        await self.wait_skill('threed-looking')
        await self.call_from_feed(worker, 'load_skill', skill_name='threed-looking')
        fixture = """import bpy, m3d
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.context.scene.unit_settings.scale_length = unit
bpy.ops.object.empty_add(location=(1/unit, -0.5/unit, 0), rotation=(0, 0, 0.6))
mount = bpy.context.object
mount.scale = (-1, 1.5, 1.2)
bpy.ops.mesh.primitive_cube_add(size=0.06/unit)
subject = bpy.context.object
subject.name = "Subject"
subject.parent = mount
subject.location = (0.12/unit, 0, 0.03/unit)
bpy.ops.object.camera_add(location=(1/unit, -1/unit, 0.5/unit))
camera = bpy.context.object
camera.name = "Mount camera"
camera.data.clip_end = 10 / unit
camera.constraints.new(type="TRACK_TO").target = subject
bpy.context.scene.camera = camera
m3d.save(source)
"""
        for unit in (1, 0.001):
            with self.subTest(metres_per_unit=unit):
                source = workspace / 'mounted.m3d'
                await self.call_from_feed(worker, 'run_python', packages='ThreeD', script=fixture,
                                          inputs=f'unit: {unit}\nsource: {source}', paths=f'{workspace} rw')
                generated = workspace / 'fill_a_shadow_without_flattening.m3d'
                generated.unlink(missing_ok=True)
                answer = await self.call_from_feed(worker, 'run_python_file', path=str(example), packages='ThreeD',
                                                   inputs=f'source: {source}\ndestination: {workspace}', paths=f'{workspace} rw')
                reply = '\n'.join(c.text for c in answer.chunks if isinstance(c, TextChunk))
                self.assertIn('analyze_model(', reply)
                followup = reply[reply.index('analyze_model('):].splitlines()[0]
                call = ast.parse(followup, mode='eval').body
                arguments = {kw.arg: ast.literal_eval(kw.value) for kw in call.keywords}
                self.assertEqual(Path(arguments['scene']), generated)
                self.assertEqual(arguments['camera'], 'Mount camera')
                self.assertEqual(arguments['object_name'], 'Subject')
                analysis = await self.call_from_feed(worker, 'analyze_model', **arguments)
                details = ''.join(c.text for c in analysis.chunks if isinstance(c, TextChunk))
                self.assertIn('subject Subject: in frame', details)
                fill = next(line for line in details.splitlines() if line.startswith('Fill:'))
                self.assertIn('off axis', fill)
                self.assertNotIn('behind emitting face', fill)
                scene = decode_m3d(generated.read_bytes()).scene
                self.assertEqual(scene.unit, unit)
                nodes = {node.name: node for node in scene.iter_nodes()}
                matrix = nodes['Fill'].world_matrix()
                lamp = matrix.transform_point(0, 0, 0)
                target = nodes['Subject'].world_matrix().transform_point(0, 0, 0)
                delta = tuple(t - p for t, p in zip(target, lamp))
                self.assertAlmostEqual(math.hypot(*delta) * unit, math.hypot(0.08, -0.13, 0.06), places=6)
                axis = matrix.transform_dir(0, 0, -1)
                cosine = sum(a*d for a,d in zip(axis, delta)) / (math.hypot(*axis) * math.hypot(*delta))
                self.assertAlmostEqual(cosine, 1.0, places=6)
                data = LightData.from_lib(nodes['Fill'].payload, unit=unit)
                self.assertAlmostEqual(data.size * unit, 0.12)
                self.assertAlmostEqual(data.energy, 0.13)

    async def test_stock_artists_discover_read_and_execute_examples(self):
        from tests.base import ROOT
        from modules.graphics3d.lib.micro3d import CADBody, decode_m3d, is_geometry
        from modules.graphics3d.lib.micro3d_masks.blender import LightData
        self.allow_loud('roles.grouping_overflow')
        self.register(self.kernel, 'finish_task', arguments=(A('answer'), A('attachments', 'chunks', optional=True)))
        self.register(self.kernel, 'set_my_name', arguments=(A('text'),))
        workspace = Path(self.workspace)
        seed_folder = Path(ROOT, 'modules/graphics3d/.workspace_seed/3d')
        for name in ('teapot_studio.m3d', 'gallery.m3d', 'street-pavilion.m3d'):
            shutil.copyfile(seed_folder / name, workspace / name)
        skills = ('cad', 'rendering', 'materials', 'lighting', 'modeling', 'detailing', 'looking', 'camera', 'diagnostics')
        for suffix in skills:
            name = 'threed-' + suffix
            await self.wait_skill(name)
            folder = Path(self.catalog().find(name).folder) / 'scripts'
            worker = self.agent()
            await self.call_module_async('roles', 'roles_set', worker, 'graphics3d.artist')
            await self.call_from_feed(worker, 'load_skill', skill_name='files')
            answer = await self.call_from_feed(worker, 'load_skill', skill_name=name)
            def text(message):
                return '\n'.join(c.text for c in message.chunks if isinstance(c, TextChunk))
            self.assertIn('scripts/INDEX.md', text(answer))
            self.assertNotIn('Bind destination to a writable', text(answer))
            # The stock tree is listed under the launch root. The stand installs a second copy
            # in a custom modules directory, where the known index exercises the portable read grant.
            shipped = Path(ROOT, 'modules/graphics3d/.skills', name, 'scripts')
            listed = await self.call_from_feed(worker, 'list_dir', path=str(shipped))
            index = await self.call_from_feed(worker, 'read_file', path=str(folder / 'INDEX.md'))
            self.assertFalse(self.allowed(worker, 'list_dir', {'path': str(shipped.parent.parent)}))
            files = sorted(folder.glob('*.py'))
            fixtures = ('prepare_studio_render_scene', 'extrude_dimensioned_profile')
            files.sort(key=lambda f: f.stem not in fixtures)
            self.assertGreaterEqual(len(files), 5)
            for path in files:
                with self.subTest(script=path.name):
                    self.assertIn(path.name, text(listed))
                    self.assertIn(path.name, text(index))
                    read = await self.call_from_feed(worker, 'read_file', path=str(path))
                    code = path.read_text(encoding='utf-8')
                    self.assertEqual(code.splitlines()[2], '# example code')
                    self.assertIn(code.strip().splitlines()[-1], text(read))
                    inputs = [f'destination: {workspace}']
                    if 'm3d.load(source' in code:
                        fixture = code.split('inputs: source = readable path to ', 1)[1].split(' ', 1)[0]
                        inputs.append(f'source: {workspace / fixture}')
                    if path.stem == 'load_font_file_with_fallback':
                        inputs.append(f'font_path: {workspace / "absent.ttf"}')
                    if 'm3d.load(comparison' in code:
                        inputs.append(f'comparison: {workspace / "shape_a_metal_highlight.m3d"}')
                    runnable = workspace / path.name
                    runnable.write_text(code+'\npublish_result("example finished")', encoding='utf-8')
                    result = await self.call_from_feed(worker, 'run_python_file', packages='ThreeD', path=str(runnable),
                                                       inputs='\n'.join(inputs), paths=f'{workspace} rw')
                    self.assertIn('example finished', text(result))
                    if 'm3d.save(' in code:
                        restored = decode_m3d((workspace/(path.stem+'.m3d')).read_bytes()).scene
                        self.assertGreater(len(list(restored.iter_nodes())), 1)

        def output(stem):
            return decode_m3d((workspace / (stem + '.m3d')).read_bytes()).scene

        sector = output('notch_a_mesh_sector')
        body, = [node for node in sector.iter_nodes() if is_geometry(node.payload)]
        self.assertEqual(body.name, 'Notched sector')
        measure = sector.measure(body)
        self.assertTrue(measure.closed)
        self.assertFalse(measure.inside_out)
        # 24 circular segments span this quarter turn. The notch removes 0.8 × 0.6 × 2.
        self.assertAlmostEqual(measure.volume, 24 * (5**2 - 2**2) * math.sin(math.pi / 48) - 0.96, places=5)

        for stem, features in (
            ('advanced_sector_with_countersinks', ['PlaneFeature', 'SketchFeature', 'Revolve', 'Hole']),
            ('advanced_twin_rib_support', ['PlaneFeature', 'SketchFeature', 'Extrude', 'SketchFeature', 'Extrude']),
        ):
            scene = output(stem)
            part, = [node for node in scene.iter_nodes() if isinstance(node.payload, CADBody)]
            self.assertTrue(scene.measure(part).closed)
            self.assertEqual([type(feature).__name__ for feature in part.payload.stack], features)
            if stem == 'advanced_sector_with_countersinks':
                surfaces = [type(face.surface).__name__ for face in part.payload.body().brep.faces()]
                self.assertEqual(surfaces.count('ConeSurface'), 2)
                self.assertEqual(surfaces.count('CylinderSurface'), 4)
            else:
                self.assertEqual(scene.measure(part).box, ((-20, -16, 0), (20, 16, 22)))
                self.assertAlmostEqual(scene.measure(part).volume, 9368)

        scene = output('extrude_editable_cyrillic_lettering')
        text_node = next(node for node in scene.iter_nodes() if node.name == 'Raised lettering')
        self.assertEqual(text_node.payload.text, 'ОБЪЁМ')
        low, high = scene.measure(text_node).box
        self.assertAlmostEqual(high[2] - low[2], 0.003)

        studio = output('prepare_studio_render_scene')
        self.assertTrue(studio.auto_exposure)
        control = output('isolate_key_baseline')
        key_only = output('isolate_key_for_test_frame')
        for locked in (control, key_only, output('prepare_repeatable_render_pair')):
            self.assertFalse(locked.auto_exposure)
            self.assertEqual(locked.exposure_compensation, studio.exposure_compensation)

        def energies(scene):
            return {node.name: LightData.from_lib(node.payload, scene.unit).energy for node in scene.lights()}
        self.assertEqual(energies(control)['Key'], energies(key_only)['Key'])
        self.assertGreater(energies(control)['Fill'], 0)
        self.assertEqual(energies(key_only)['Fill'], 0)

        def key_distance(scene):
            nodes = {node.name: node for node in scene.iter_nodes()}
            return math.dist(nodes['Key'].world_matrix().transform_point(0, 0, 0),
                             nodes['Subject'].world_matrix().transform_point(0, 0, 0))

        doubled = output('size_area_key_by_distance')
        self.assertAlmostEqual(key_distance(doubled), 2 * key_distance(studio))
        self.assertAlmostEqual(energies(doubled)['Key'], 4 * energies(studio)['Key'])
        pair = {node.name: node for node in output('compare_ortho_and_perspective').cameras()}
        for direction in ((1, 0, 0), (0, 1, 0), (0, 0, -1)):
            a = pair['Technical'].world_matrix().transform_dir(*direction)
            b = pair['Hero'].world_matrix().transform_dir(*direction)
            self.assertLess(math.dist(a, b), 1e-6)

        cameras = {node.name: node for node in output('choose_three_quarter_view').cameras()}
        hero, end = cameras['Hero'], cameras['EndOn']
        self.assertEqual(hero.payload.focal_mm, end.payload.focal_mm)
        self.assertAlmostEqual(hero.translation.z, end.translation.z)
        self.assertAlmostEqual(math.hypot(hero.translation.x, hero.translation.y),
                               math.hypot(end.translation.x, end.translation.y))
        self.assertAlmostEqual(math.degrees(math.atan2(hero.translation.y, hero.translation.x)), -65, places=4)

        for stem in ('preview_scene_lighting', 'proof_material_assignments'):
            png = (workspace / (stem + '.png')).read_bytes()
            self.assertEqual(png[:8], bytes.fromhex('89504e470d0a1a0a'))
            self.assertEqual(struct.unpack_from('>II', png, 16), (144, 96))
        self.assertIn('<svg', (workspace / 'export_hidden_line_drawing.svg').read_text(encoding='utf-8'))

        rejected = await self.call_from_feed(worker, 'run_python', packages='ThreeD',
                                              script='# example code\nimport requests')
        self.assertIn('requests', text(rejected))
        self.assertIn('not available', text(rejected))
