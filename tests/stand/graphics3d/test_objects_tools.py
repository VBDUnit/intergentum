# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы объектов, модификаторов и внешнего вида на стенде (ТЗ захода 2 v2 §2.2, заход 2б): создать по типу Blender с
параметрами, изменить позу и параметры, копии рядом, группа, объединение и разбор, стек модификаторов, материал, мир,
активная камера и кадрирование; отказы по вине входа — словами, без ERROR.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import math
from pathlib import Path

from tests.base import ROOT
from tests.stand.graphics3d.test_mesh_tools import MeshToolsStand
from tests.stand.graphics3d.test_tools import _ToolCalls


class ObjectsToolsStand(_ToolCalls):
    two_boxes = MeshToolsStand.two_boxes

    async def keep(self, chunk):
        """Вернуть в ленту исходную версию без повторного чтения файла."""
        from kernel.entities.message import Message
        from tests._support.frames import as_module
        with as_module('tester'):
            self.kernel.activities.kernel_add_message_atomic(self.root, Message((chunk,), author=self.root))
        return chunk.attachment_reference

    async def names(self, scene):
        return {node.name for node in (await self.decoded(scene)).iter_nodes()}

    async def test_create_and_modify_by_blender_names(self):
        desk_input = self.two_boxes()
        text, (scene,) = await self.answer('create_object', scene=desk_input.attachment_reference, type='uv_sphere', name='ball',
                                           location='[3, 0, 1]', parameters='radius: 0.5\nsegments: 16')
        self.assertIn('created ball (UV_SPHERE)', text, text)
        self.assertIn('ball', await self.names(scene))
        text, (scene,) = await self.answer('modify_object', scene=await self.keep(scene), object_name='ball',
                                           parameters='radius: 1.5', name='globe', location='[4, 0, 1.5]')
        self.assertIn('parameters set (radius)', text, text)
        self.assertIn('ball renamed to globe', text, text)
        decoded = await self.decoded(scene)
        globe = next(node for node in decoded.iter_nodes() if node.name == 'globe')
        self.assertAlmostEqual(decoded.measure(globe).box[1][2] - decoded.measure(globe).box[0][2], 3.0, places=1)
        self.assert_no_warnings(self.kernel)

    async def test_parameter_refusal_and_sibling_edits_use_the_selected_revision(self):
        desk_input = self.two_boxes()
        base = desk_input.attachment_reference
        text, chunks = await self.answer('create_object', scene=base, type='TUBE',
                                         name='shell', parameters='sector: 180')
        self.assertFalse(chunks)
        self.assertIn(base, text)
        self.assertIn('modify sector in degrees', text)
        self.assertIn('radius1=', text)
        _, (tube,) = await self.answer('create_object', scene=base, type='TUBE', name='shell')
        first = await self.keep(tube)
        _, (lamp,) = await self.answer('create_object', scene=base, type='LIGHT', name='key')
        second = await self.keep(lamp)
        info, _ = await self.answer('get_object_info', scene=first, object_name='box')
        self.assertIn('additional generator fields for modify_object:', info)
        self.assertIn('width_segs', info)
        left, _ = await self.answer('get_scene_info', scene=first, faces='false')
        right, _ = await self.answer('get_scene_info', scene=second, faces='false')
        self.assertIn('shell', left)
        self.assertNotIn('shell', right)
        self.assertIn('key', right)
        _, (result,) = await self.answer('modify_object', scene=first, object_name='shell', parameters='sector: 180')
        reloaded = await self.decoded(result)
        shell = next(node for node in reloaded.iter_nodes() if node.name == 'shell')
        self.assertEqual(shell.payload.sector, 180)
        self.assertTrue(reloaded.measure(shell).closed)
        self.assertNotIn('key', await self.names(result))
        self.assert_no_warnings(self.kernel)

    async def test_object_reference_covers_the_installed_mask(self):
        from modules.graphics3d.object_guide import NOTES, object_card
        from modules.graphics3d.lib.micro3d_masks import blender

        path = Path(ROOT, 'modules/graphics3d/.skills/threed-modeling/references/object-types.md')
        reference = path.read_text(encoding='utf-8')
        desk_input = self.two_boxes()
        self.assertEqual(set(NOTES), set(blender.OBJECT_TYPES))
        for kind in blender.OBJECT_TYPES:
            with self.subTest(kind=kind):
                card = object_card(kind)
                self.assertIn(card, reference)
                text, chunks = await self.answer('create_object', scene=desk_input.attachment_reference, type=kind,
                                                 parameters='unknown_field: 1')
                self.assertFalse(chunks)
                self.assertIn(card, text)

    async def test_lights_and_cameras(self):
        desk_input = self.two_boxes()
        text, (scene,) = await self.answer('create_object', scene=desk_input.attachment_reference, type='LIGHT', name='sun',
                                           parameters='light_type: SUN\nenergy: 3')
        self.assertIn('created sun (LIGHT)', text, text)
        text, (scene,) = await self.answer('frame_objects', scene=await self.keep(scene))
        self.assertIn('added camera', text, text)
        self.assertIn('frames the whole scene', text, text)
        self.assertIsNotNone((await self.decoded(scene)).active_camera())

    async def test_area_light_uses_physical_size_and_preserves_saved_brightness(self):
        masks = importlib.import_module('modules.graphics3d.lib.micro3d_masks')
        for unit in (1.0, 0.001):
            with self.subTest(unit=unit):
                scene = self.m3d.Scene(unit=unit)
                width, height = 0.04 / unit, 0.025 / unit
                scene.add_light(self.m3d.AreaLight(width=width, height=height, intensity=0.125),
                                name='legacy', parent=masks.container(scene))
                name = f'lights-{unit:g}'
                named = self.attach(name, self.m3d.encode_m3d(scene))
                parameters = f'light_type: AREA\nenergy: 6\nshape: RECTANGLE\nsize: {width}\nsize_y: {height}'
                text, results = await self.answer('create_object', scene=named.attachment_reference, type='LIGHT',
                                                  name='softbox', parameters=parameters)
                self.assertEqual(len(results), 1, text)
                result, = results
                named = self.attach(name, bytes(await result.read_all_async()))
                _, (result,) = await self.answer('modify_object', scene=named.attachment_reference, object_name='legacy',
                                                 parameters='color: [0.8, 0.9, 1]')
                decoded = await self.decoded(result)
                lamps = {node.name: node.payload for node in decoded.lights()}
                self.assertAlmostEqual(lamps['softbox'].luminance(unit), 6 / (math.pi * 0.04 * 0.025))
                self.assertAlmostEqual(lamps['legacy'].luminance(unit), 0.125)
                self.assertEqual(lamps['legacy'].color, (0.8, 0.9, 1.0))

    async def test_copies_groups_join_and_separate(self):
        desk_input = self.two_boxes()
        text, (scene,) = await self.answer('duplicate_object', scene=desk_input.attachment_reference, object_name='lid', count='3',
                                           offset='[2, 0, 0]')
        self.assertEqual(text.count('Lid') + text.count('lid.'), text.count('Lid') + text.count('lid.'))
        names = await self.names(scene)
        self.assertGreaterEqual(len([name for name in names if name.startswith('lid')]), 4, names)
        text, (scene,) = await self.answer('group_objects', scene=await self.keep(scene), objects='box, lid', name='set')
        self.assertIn('group set', text, text)
        text, (scene,) = await self.answer('join_objects', scene=await self.keep(scene), objects='box, lid')
        self.assertIn('joined into box', text, text)
        self.assertNotIn('lid', await self.names(scene))
        text, (scene,) = await self.answer('separate_object', scene=await self.keep(scene), object_name='box')
        self.assertIn('box separated', text, text)
        self.assertGreaterEqual(len(await self.names(scene)), 4)

    async def test_modifier_stack(self):
        desk_input = self.two_boxes()
        text, (scene,) = await self.answer('add_modifier', scene=desk_input.attachment_reference, object_name='box', type='bevel',
                                           parameters='width: 0.1')
        self.assertIn('modifier 0', text, text)
        text, (scene,) = await self.answer('set_modifier', scene=await self.keep(scene), object_name='box', modifier='0',
                                           parameters='width: 0.2')
        self.assertIn('modifier 0 set', text, text)
        text, (scene,) = await self.answer('apply_modifiers', scene=await self.keep(scene), object_name='box')
        self.assertIn('it is a mesh now', text, text)
        text, chunks = await self.answer('add_modifier', scene=desk_input.attachment_reference, object_name='box', type='subsurf')
        self.assertEqual(chunks, ())
        self.assertIn('more segments', text, 'отказ с рецептом масок')

    async def test_material_and_world(self):
        desk_input = self.two_boxes()
        text, (scene,) = await self.answer('set_material', scene=desk_input.attachment_reference, object_name='box', material_name='oak',
                                           parameters='base_color: [0.5, 0.3, 0.1, 1]\nroughness: 0.7')
        self.assertIn('material oak (STANDARD)', text, text)
        decoded = await self.decoded(scene)
        box = next(node for node in decoded.iter_nodes() if node.name == 'box')
        self.assertEqual(box.material.name, 'oak')
        text, (scene,) = await self.answer('set_world', scene=await self.keep(scene), color='[0.1, 0.2, 0.3]', strength='2')
        self.assertIn('world set', text, text)

    async def test_refusals_are_words(self):
        desk_input = self.two_boxes()
        cases = (('create_object', dict(type='DRAGON'), 'UV_SPHERE'),
                 ('create_object', dict(type='CUBE', parameters='size 2'), 'key: value'),
                 ('modify_object', dict(object_name='ghost', location='[0, 0, 0]'), 'ghost'),
                 ('modify_object', dict(object_name='box'), 'nothing to change'),
                 ('modify_object', dict(object_name='box', name='lid'), 'taken'),
                 ('join_objects', dict(objects='box'), 'at least two'),
                 ('duplicate_object', dict(object_name='box', count='3', rotation='0 0 1'), 'pattern'),
                 ('set_material', dict(object_name='box', type='VELVET'), 'STANDARD'),
                 ('set_active_camera', dict(camera='box'), 'not a camera'))
        for tool, arguments, words in cases:
            with self.subTest(tool=tool, arguments=arguments):
                text, chunks = await self.answer(tool, scene=desk_input.attachment_reference, **arguments)
                self.assertEqual(chunks, ())
                self.assertIn(words, text)
                self.assertIn('desk.m3d', text)
        self.assert_no_warnings(self.kernel)

    async def test_merge_scenes_and_import_of_m3d_into_a_scene(self):
        desk_input = self.two_boxes()
        shelf_input = self.two_boxes('shelf')
        text, (scene,) = await self.answer('merge_scenes', scene=desk_input.attachment_reference, other=shelf_input.attachment_reference, name='shelf',
                                           location='[5, 0, 0]')
        self.assertIn('merged the other scene as shelf', text, text)
        names = await self.names(scene)
        self.assertIn('shelf', names)
        self.assertGreaterEqual(len([name for name in names if name.startswith('box')]), 2, names)
        text, (scene,) = await self.answer('import_model', filepath=shelf_input.attachment_reference, scene=desk_input.attachment_reference, name='copy')
        self.assertIn('merged the other scene as copy', text, text)

    async def test_merge_preserves_nodes_referenced_by_constraints_and_light_links(self):
        from modules.graphics3d.lib import micro3d_masks as masks
        m = self.m3d
        for link in ('up', 'light'):
            with self.subTest(link=link):
                dest, source = m.Scene(), m.Scene()
                masks.container(dest)
                world = masks.container(source)
                target = source.add_box(parent=world, name='subject', translation=(4, 1, 0))
                if link == 'up':
                    camera = source.add_camera(parent=world, translation=(2, 1, 5))
                    source.set_constraint(camera, m.LookAtConstraint(target, up_node=world))
                else:
                    source.add_light(m.PointLight(include=[world]), parent=world)
                dest_input = self.attach(link + 'base', m.encode_m3d(dest))
                src_input = self.attach(link, m.encode_m3d(source))
                text, chunks = await self.answer('merge_scenes', scene=dest_input.attachment_reference, other=src_input.attachment_reference,
                                                 name='rig')
                self.assertEqual(len(chunks), 1, text)
                restored = await self.decoded(chunks[0])
                rig = next(n for n in restored.iter_nodes() if n.name == 'rig')
                if link == 'up':
                    self.assertIs(restored.cameras()[0]._constraint.up_node, rig)
                else:
                    lamp = next(n.payload for n in restored.iter_nodes() if isinstance(n.payload, m.Light))
                    self.assertEqual(lamp.include, {rig.id})

    async def test_merge_does_not_rename_or_move_the_destination_container(self):
        base = self.m3d.Scene(unit=0.001)
        world = base.add_empty(name='world')
        base.add_box(name='kept', parent=world, translation=(2, 0, 0))
        base_input = self.attach('base', self.m3d.encode_m3d(base))
        other = self.m3d.Scene()
        empty_input = self.attach('empty', self.m3d.encode_m3d(other))
        group = other.add_empty(name='world')
        other.add_box(name='part', parent=group, translation=(3, 0, 0))
        tree_input = self.attach('tree', self.m3d.encode_m3d(other))
        other.add_box(name='separate', translation=(4, 0, 0))
        forest_input = self.attach('forest', self.m3d.encode_m3d(other))

        for item in (empty_input, tree_input, forest_input):
            source = item.custom_tail
            with self.subTest(source=source):
                name = 'world' if source == 'tree' else 'imported'
                text, (result,) = await self.answer('merge_scenes', scene=base_input.attachment_reference, other=item.attachment_reference,
                                                   name=name, location='[7, 0, 0]')
                decoded = await self.decoded(result)
                world, = decoded.root.children
                self.assertEqual((world.name, world.translation.x, decoded.unit), ('world', 0, 0.001))
                self.assertEqual((world.children[0].name, world.children[0].translation.x), ('kept', 2))
                if source == 'empty':
                    self.assertIn('the other scene is empty', text)
                    self.assertEqual(len(world.children), 1)
                else:
                    imported = world.children[1]
                    self.assertEqual((imported.name, imported.translation.x),
                                     ('world.001' if source == 'tree' else 'imported', 7))
                    nodes = {node.name: node for node in decoded.iter_nodes(imported)}
                    self.assertEqual(nodes['part'].translation.x, 3)
                    if source == 'forest':
                        self.assertEqual(nodes['separate'].translation.x, 4)

    async def test_curves_into_meshes(self):
        desk_input = self.two_boxes()
        text, (scene,) = await self.answer('create_curve', scene=desk_input.attachment_reference, name='frame', closed='true',
                                           points='0 0 0\n2 0 0\n2 2 0\n0 2 0',
                                           holes='0.5 0.5 0\n1.5 0.5 0\n1.5 1.5 0\n0.5 1.5 0')
        self.assertIn('created frame (shape with 1 holes', text, text)
        text, (scene,) = await self.answer('curve_to_mesh', scene=await self.keep(scene), object_name='frame',
                                           operation='extrude', parameters='height: 0.3')
        self.assertIn('created frame_mesh from frame (extrude)', text, text)
        decoded = await self.decoded(scene)
        made = next(node for node in decoded.iter_nodes() if node.name == 'frame_mesh')
        self.assertAlmostEqual(decoded.measure(made).volume, 0.9, places=3)
        text, chunks = await self.answer('create_curve', scene=desk_input.attachment_reference, points='0 0\n1 1')
        self.assertEqual(chunks, ())
        self.assertIn('x y z', text)

    async def test_textures_keep_the_material_numbers(self):
        desk_input = self.two_boxes()
        text, (scene,) = await self.answer('set_material', scene=desk_input.attachment_reference, object_name='box', material_name='tiles',
                                           parameters='roughness: 0.2')
        text, (scene,) = await self.answer('set_texture', scene=await self.keep(scene), object_name='box',
                                           texture_type='checker', parameters='scale: 4')
        self.assertIn('box: checker texture in base_color', text, text)
        decoded = await self.decoded(scene)
        box = next(node for node in decoded.iter_nodes() if node.name == 'box')
        masks = __import__('modules.graphics3d.lib.micro3d_masks', fromlist=['blender'])
        settings = masks.blender.material_settings(box.material)
        self.assertEqual((settings['base_color'], settings['roughness'], settings['name']), ('texture', 0.2, 'tiles'))
        text, chunks = await self.answer('set_texture', scene=desk_input.attachment_reference, object_name='box', texture_type='image')
        self.assertEqual(chunks, ())
        self.assertIn('image:', text)

    async def test_new_scene_carries_the_axes_table(self):
        masks = __import__('modules.graphics3d.lib.micro3d_masks', fromlist=['scene_axes'])
        made = await self.effector('generator_model_scene').invoke_async(
            {'unit': 1.0}, {'axes': {'x': '-x', 'y': '+z', 'z': '+y'}})
        self.assertEqual(masks.scene_axes(await self.decoded(made)), {'x': '-x', 'y': '+z', 'z': '+y'})
        _, (scene,) = await self.answer('scene_new', name='plain')
        self.assertEqual(masks.scene_axes(await self.decoded(scene)), masks.DEFAULT_AXES)

    async def test_material_on_faces_and_a_gradient(self):
        desk_input = self.two_boxes()
        text, (scene,) = await self.answer('set_material', scene=desk_input.attachment_reference, object_name='box', material_name='red',
                                           parameters='base_color: [1, 0, 0, 1]', faces='1, 2')
        self.assertIn('on faces 1, 2', text, text)
        decoded = await self.decoded(scene)
        box = next(node for node in decoded.iter_nodes() if node.name == 'box')
        masks = __import__('modules.graphics3d.lib.micro3d_masks', fromlist=['blender'])
        self.assertEqual(masks.blender.material_settings(box.material)['kind'], 'MULTI')
        text, (scene,) = await self.answer('set_texture', scene=desk_input.attachment_reference, object_name='lid',
                                           texture_type='gradient', parameters='kind: radial')
        self.assertIn('lid: gradient texture in base_color', text, text)
        text, chunks = await self.answer('set_material', scene=desk_input.attachment_reference, object_name='box', faces='ZZ')
        self.assertEqual(chunks, ())
        self.assertIn("no face 'ZZ'", text)

    async def test_material_from_a_node_graph(self):
        desk_input = self.two_boxes()
        graph = ('nodes:\n'
                 '  pattern: {type: tex, texture: {type: checker, scale: 4}}\n'
                 '  base: {type: diffuse, color: pattern}\n'
                 '  shine: {type: ggx, f0: [0.04, 0.04, 0.04], roughness: 0.3}\n'
                 '  top: {type: layer, top: shine, bottom: base}\n'
                 'outputs:\n'
                 '  surface: top\n')
        text, (scene,) = await self.answer('set_material_nodes', scene=desk_input.attachment_reference, object_name='box',
                                           material_name='tiles', nodes=graph)
        self.assertIn('box: material tiles from a graph (surface)', text, text)
        _, (frame,) = await self.answer('render_scene', scene=await self.keep(scene), resolution_x='32',
                                        resolution_y='24')
        self.assertEqual(frame.type_hint, 'image/png')
        for nodes, words in (('nodes: {a: {type: velvet}}\noutputs: {surface: a}', 'type is one of'),
                             ('nodes: {a: {type: mix, a: b, b: a, w: 0.5}, b: {type: add, a: a, b: 1}}\n'
                              'outputs: {surface: a}', 'loops back'),
                             ('nodes: [', 'nodes:')):
            with self.subTest(nodes=nodes):
                text, chunks = await self.answer('set_material_nodes', scene=desk_input.attachment_reference, object_name='box',
                                                 material_name='x', nodes=nodes)
                self.assertEqual(chunks, ())
                self.assertIn(words, text)
        self.assert_no_warnings(self.kernel)

    async def test_spatial_material_is_readable_without_a_shading_point(self):
        m = self.m3d
        scene = m.Scene()
        texture = m.Noise(mapping=m.BoxMap())
        scene.add_box(name='object', material=m.StandardMaterial(base_color=texture))
        surface_input = self.attach('surface', m.encode_m3d(scene))
        for tool, kwargs in (('get_scene_info', {'faces': 'false'}), ('get_object_info', {'object_name': 'object'})):
            text, chunks = await self.answer(tool, scene=surface_input.attachment_reference, **kwargs)
            self.assertEqual(chunks, ())
            self.assertIn('Noise BoxMap(object_position, object_normal)', text, text)

    async def test_one_body_only_limits_measures_and_contacts(self):
        m = self.m3d
        scene = m.Scene()
        scene.add_box(name='selected')
        group = scene.add_empty(name='pair')
        for x in (4, 8):
            scene.add_box(name=f'other{x}', parent=group, translation=(x, 0, 0))
        pair_input = self.attach('pair', m.encode_m3d(scene))
        text, _ = await self.answer('analyze_model', scene=pair_input.attachment_reference, object_name='selected')
        self.assertIn('whole scene', text)
        self.assertIn('FLOATING', text)
        self.assertIn('none detected', text)
