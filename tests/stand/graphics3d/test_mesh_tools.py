# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы правки сцены на стенде (ТЗ захода 2 v2 §2.2): выдавить по имени грани из отчёта → отчёт, касания, новая
версия того же имени; булеан касающихся тел — находка «ничего не вырезано»; удаление; `analyze_model` — кто кого
касается; отказы по вине входа — словами ответа, без ERROR.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import math

from tests.stand.graphics3d._support import MODULE
from tests.stand.graphics3d.test_tools import _ToolCalls


class MeshToolsStand(_ToolCalls):
    def two_boxes(self, tail='desk'):
        masks = importlib.import_module(f'modules.{MODULE}.lib.micro3d_masks')
        scene = self.m3d.Scene()
        masks.container(scene)
        masks.set_units(scene, 'bpy')
        masks.blender.create_object(scene, 'CUBE', name='box', size=2, location=(0, 0, 1))
        masks.blender.create_object(scene, 'CUBE', name='lid', size=1, location=(0, 0, 2.5))
        return self.attach(tail, self.m3d.encode_m3d(scene))

    async def test_extrude_by_a_reported_face_gives_a_new_version_of_the_same_name(self):
        desk_input = self.two_boxes()
        text, (scene,) = await self.answer('extrude_faces', scene=desk_input.attachment_reference, object_name='box', faces='1',
                                           amount='0.5')
        self.assertIn('desk', scene.visible_name)
        self.assertIn('collapsed to an editable mesh', text, text)
        self.assertIn('contacts of the changed objects', text, text)
        decoded = await self.decoded(scene)
        box = next(node for node in decoded.iter_nodes() if node.name == 'box')
        self.assertGreater(decoded.measure(box).volume, 8.0)
        self.assert_no_warnings(self.kernel)

    async def test_boolean_of_touching_bodies_says_nothing_was_cut(self):
        desk_input = self.two_boxes()
        text, (scene,) = await self.answer('boolean_operation', scene=desk_input.attachment_reference, object_name='box', target='lid',
                                           operation='difference')
        self.assertIn('nothing was cut', text, text)

    async def test_delete_and_analyze(self):
        desk_input = self.two_boxes()
        text = (await self.answer('analyze_model', scene=desk_input.attachment_reference))[0]
        self.assertIn('touches', text, text)
        self.assertIn('by face', text, text)
        text, (scene,) = await self.answer('delete_object', scene=desk_input.attachment_reference, object_name='lid')
        self.assertNotIn('lid', {node.name for node in (await self.decoded(scene)).iter_nodes()})

    async def test_refusals_are_words(self):
        desk_input = self.two_boxes()
        cases = ((('extrude_faces',), dict(object_name='box', faces='ZZ')), 'step 1 (extrude)'), \
            ((('boolean_operation',), dict(object_name='box', target='lid', operation='XOR')), 'UNION'), \
            ((('move_vertices',), dict(object_name='box', vertices='1-2', offset='[0, 0, 1]')), 'K-M-N'), \
            ((('inset_faces',), dict(object_name='box', faces='1', amount='2')), 'below 1'), \
            ((('bridge_faces',), dict(object_name='box', faces='1')), 'exactly two')
        for ((tool,), arguments), words in cases:
            with self.subTest(tool=tool):
                text, chunks = await self.answer(tool, scene=desk_input.attachment_reference, **arguments)
                self.assertIn(words, text)
                self.assertEqual(chunks, ())
        self.assert_no_warnings(self.kernel)

    async def test_object_info_edges_and_cleanup(self):
        desk_input = self.two_boxes()
        text = (await self.answer('get_object_info', scene=desk_input.attachment_reference, object_name='box'))[0]
        self.assertIn('object box: CUBE', text, text)
        self.assertIn('size=2', text, text)
        text = (await self.answer('select_edges_by_angle', scene=desk_input.attachment_reference, object_name='box'))[0]
        self.assertIn('12 edges', text, text)
        text = (await self.answer('select_edges_by_angle', scene=desk_input.attachment_reference, object_name='box', angle='120'))[0]
        self.assertIn('no edge', text, text)
        text, (scene,) = await self.answer('mesh_cleanup', scene=desk_input.attachment_reference, object_name='box',
                                           operation='merge_by_distance')
        self.assertIn('merge by distance done', text, text)
        text, chunks = await self.answer('mesh_cleanup', scene=desk_input.attachment_reference, object_name='box', operation='melt')
        self.assertEqual(chunks, ())
        self.assertIn('MERGE_BY_DISTANCE', text)
        self.assert_no_warnings(self.kernel)

    async def test_check_settings_live_in_the_scene(self):
        desk_input = self.two_boxes()
        text, (scene,) = await self.answer('scene_check_settings', scene=desk_input.attachment_reference, rule='tiny', enabled='false',
                                           surface_angle='45')
        self.assertIn('rule TINY: off', text, text)
        self.assertIn('angle 45', text, text)
        decoded = await self.decoded(scene)
        self.assertFalse(decoded.check.as_dict()['rules']['TINY']['enabled'])
        self.assertEqual(decoded.surfaces.as_dict()['angle'], 45.0)
        text = (await self.answer('scene_check_settings', scene=desk_input.attachment_reference, rule='OPEN', threshold='0.2'))[0]
        self.assertIn('ratio = 0.2', text, text)
        text, chunks = await self.answer('scene_check_settings', scene=desk_input.attachment_reference, rule='NOPE', enabled='true')
        self.assertEqual(chunks, ())
        self.assertIn('FLOATING', text)

    async def test_cad_boolean_refuses_empty_or_unchanged_result(self):
        masks = importlib.import_module(f'modules.{MODULE}.lib.micro3d_masks')
        m = self.m3d
        scene = m.Scene()
        container = masks.container(scene)
        masks.set_units(scene, 'bpy')
        for x, name in ((0, 'plate'), (20, 'tool')):
            body = m.CADBody(stack=[m.SketchFeature('rect', plane='XY', entities=m.rect(x, 0, 8, 8)),
                                    m.Extrude(4, name='stock')])
            scene.add_body(body, name=name, parent=container)
        stock_input = self.attach('stock', m.encode_m3d(scene))
        args = dict(scene=stock_input.attachment_reference, object_name='plate', target='tool')
        for operation, code in [('DIFFERENCE', 'NO_EFFECT'), ('INTERSECT', 'BOOLEAN_EMPTY')]:
            refusal, result = await self.answer('boolean_operation', operation=operation, **args)
            self.assertIn(code, refusal)
            self.assertFalse(result)
        _, (result,) = await self.answer('boolean_operation', operation='UNION', **args)
        saved = await self.decoded(result)
        nodes = {n.name: n for n in saved.iter_nodes()}
        self.assertNotIn('tool', nodes)
        self.assertEqual(len(nodes['plate'].payload.body().brep.solids), 2)

    async def test_cad_periodic_boolean_persists_both_directions(self):
        for diameter in (6, 4):
            with self.subTest(diameter=diameter):
                await self._check_crossing(diameter)

    def crossing_scene(self, diameter):
        masks = importlib.import_module(f'modules.{MODULE}.lib.micro3d_masks')
        m = self.m3d
        scene = m.Scene()
        container = masks.container(scene)
        masks.set_units(scene, 'bpy')
        part = m.CADBody(stack=[
            m.SketchFeature('rect', plane='XY', entities=m.rect(0, 0, 40, 30)),
            m.Extrude(10, name='stock'),
            m.Hole(m.faces(name='stock.end'), [(0, 0)], diameter, name='channel')])
        tool = m.CADBody(stack=[
            m.PlaneFeature('start', offset='XZ', d=-16),
            m.SketchFeature('profile', plane='start', entities=[m.Circle2((0, 5), 2)]),
            m.Extrude(32, name='tool')])
        for obj, name in ((part, 'plate'), (tool, 'cutter')):
            scene.add_body(obj, name=name, parent=container)
        return scene

    async def test_intersection_can_be_measured_and_reused_after_elliptic_exchange(self):
        source_input = self.attach('source', self.m3d.encode_m3d(self.crossing_scene(4)))
        text, results = await self.answer('boolean_operation', scene=source_input.attachment_reference,
                                          object_name='plate', target='cutter', operation='INTERSECT')
        self.assertEqual(len(results), 1, text)
        scene = await self.decoded(results[0])
        node, = [n for n in scene.iter_nodes() if n.name == 'plate']
        self.assertEqual(len(node.payload.body().brep.solids), 2)
        # A cylinder of length 30 minus the common Steinmetz solid of two equal cylinders.
        measures = scene.measure(node)
        self.assertEqual(measures.method, 'boundary')
        self.assertFalse(measures.by_mesh)
        self.assertAlmostEqual(measures.volume, math.pi * 2**2 * 30 - 16 * 2**3 / 3, places=8)
        self.assertAlmostEqual(measures.area, 128 * math.pi, places=8)
        crossed_input = self.attach('crossed', self.m3d.encode_m3d(scene))
        text, chunks = await self.answer('export_model', scene=crossed_input.attachment_reference, format='sat')
        self.assertEqual(len(chunks), 1, text)
        transferred = self.m3d.decode_sat(bytes(await chunks[0].read_all_async()),
                                           scene=self.m3d.Scene(unit=scene.unit))
        self.assertEqual(len(transferred.root.children), 2)
        self.assertAlmostEqual(sum(transferred.scene.measure(n).volume for n in transferred.root.children),
                               measures.volume, places=7)
        text, _ = await self.answer('analyze_model', scene=crossed_input.attachment_reference, object_name='plate')
        self.assertIn('334', text, text)
        self.assertIn('boundary integrals', text, text)
        text, _ = await self.answer('get_object_info', scene=crossed_input.attachment_reference, object_name='plate')
        self.assertIn('Boolean', text, text)
        text, results = await self.answer('boolean_operation', scene=source_input.attachment_reference,
                                          object_name='cutter', target='plate', operation='DIFFERENCE')
        self.assertEqual(len(results), 1, text)
        pieces_input = self.attach('pieces', bytes(await results[0].read_all_async()))
        text, files = await self.answer('export_model', scene=pieces_input.attachment_reference, format='sat')
        self.assertEqual(len(files), 1, text)
        self.assertNotIn('Partial SAT export', text, text)
        self.assertEqual(len(self.m3d.decode_sat(bytes(await files[0].read_all_async())).root.children), 3)

    async def _check_crossing(self, diameter):
        m = self.m3d
        scene = self.crossing_scene(diameter)
        name = f'cross{diameter}'
        named = self.attach(name, m.encode_m3d(scene))
        text, results = await self.answer('boolean_operation', scene=named.attachment_reference,
                                          object_name='plate', target='cutter', operation='DIFFERENCE')
        self.assertEqual(len(results), 1, text)
        saved = await self.decoded(results[0])
        nodes = {n.name: n for n in saved.iter_nodes()}
        self.assertNotIn('cutter', nodes)
        part = nodes['plate'].payload
        self.assertIsInstance(part, m.CADBody)
        self.assertEqual(part.stack_report()[-1].status, 'ok')
        boundary = part.body().brep
        self.assertEqual(m.brep_validate(boundary), [])
        self.assertEqual(len(boundary.solids), 1)
        self.assertGreaterEqual(sum(isinstance(f.surface, m.CylinderSurface) for f in boundary.faces()), 3)

    async def test_boolean_requires_explicit_cad_conversion(self):
        masks = importlib.import_module(f'modules.{MODULE}.lib.micro3d_masks')
        m = self.m3d
        scene = m.Scene()
        container = masks.container(scene)
        masks.set_units(scene, 'bpy')
        part = m.CADBody(stack=[m.SketchFeature('rect', plane='XY', entities=m.rect(0, 0, 8, 8)),
                                m.Extrude(4, name='stock')])
        scene.add_body(part, name='plate', parent=container)
        masks.blender.create_object(scene, 'CUBE', name='tool', size=2, location=(0, 0, 4))
        mixed_input = self.attach('mixed', m.encode_m3d(scene))
        args = dict(scene=mixed_input.attachment_reference, object_name='plate', target='tool', operation='DIFFERENCE')
        refusal, attachments = await self.answer('boolean_operation', **args)
        self.assertIn('as_mesh', refusal)
        self.assertFalse(attachments)
        report, (result,) = await self.answer('boolean_operation', as_mesh='true', **args)
        self.assertIn('PolyMesh', report)
        self.assertIn('without CAD history', report)
        decoded = await self.decoded(result)
        nodes = {n.name: n for n in decoded.iter_nodes()}
        self.assertNotIn('tool', nodes)
        self.assertIsInstance(nodes['plate'].payload, m.PolyMesh)
        self.assertAlmostEqual(decoded.measure(nodes['plate']).volume, 252)
