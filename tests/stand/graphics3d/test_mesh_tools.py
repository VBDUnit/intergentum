# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы правки сцены на стенде (ТЗ захода 2 v2 §2.2): выдавить по имени грани из отчёта → отчёт, касания, новая
версия того же имени; булеан касающихся тел — находка «ничего не вырезано»; удаление; `analyze_model` — кто кого
касается; отказы по вине входа — словами ответа, без ERROR.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib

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
        self.two_boxes()
        text, (scene,) = await self.answer('extrude_faces', scene='desk.m3d', object_name='box', faces='1',
                                           amount='0.5')
        self.assertIn('desk', scene.visible_name)
        self.assertIn('collapsed to an editable mesh', text, text)
        self.assertIn('contacts of the changed objects', text, text)
        box = next(node for node in (await self.decoded(scene)).iter_nodes() if node.name == 'box')
        self.assertGreater((await self.decoded(scene)).measure(box).volume, 8.0)
        self.assert_no_warnings(self.kernel)

    async def test_boolean_of_touching_bodies_says_nothing_was_cut(self):
        self.two_boxes()
        text, (scene,) = await self.answer('boolean_operation', scene='desk.m3d', object_name='box', target='lid',
                                           operation='difference')
        self.assertIn('nothing was cut', text, text)

    async def test_delete_and_analyze(self):
        self.two_boxes()
        text = (await self.answer('analyze_model', scene='desk.m3d'))[0]
        self.assertIn('touches', text, text)
        self.assertIn('by face', text, text)
        text, (scene,) = await self.answer('delete_object', scene='desk.m3d', object_name='lid')
        self.assertNotIn('lid', {node.name for node in (await self.decoded(scene)).iter_nodes()})

    async def test_refusals_are_words(self):
        self.two_boxes()
        cases = ((('extrude_faces',), dict(object_name='box', faces='ZZ')), 'step 1 (extrude)'), \
            ((('boolean_operation',), dict(object_name='box', target='lid', operation='XOR')), 'UNION'), \
            ((('move_vertices',), dict(object_name='box', vertices='1-2', offset='[0, 0, 1]')), 'K-M-N'), \
            ((('inset_faces',), dict(object_name='box', faces='1', amount='2')), 'below 1'), \
            ((('bridge_faces',), dict(object_name='box', faces='1')), 'exactly two')
        for ((tool,), arguments), words in cases:
            with self.subTest(tool=tool):
                text, chunks = await self.answer(tool, scene='desk.m3d', **arguments)
                self.assertIn(words, text)
                self.assertEqual(chunks, ())
        self.assert_no_warnings(self.kernel)

    async def test_object_info_edges_and_cleanup(self):
        self.two_boxes()
        text = (await self.answer('get_object_info', scene='desk.m3d', object_name='box'))[0]
        self.assertIn('object box: CUBE', text, text)
        self.assertIn('size=2', text, text)
        text = (await self.answer('select_edges_by_angle', scene='desk.m3d', object_name='box'))[0]
        self.assertIn('12 edges', text, text)
        text = (await self.answer('select_edges_by_angle', scene='desk.m3d', object_name='box', angle='120'))[0]
        self.assertIn('no edge', text, text)
        text, (scene,) = await self.answer('mesh_cleanup', scene='desk.m3d', object_name='box',
                                           operation='merge_by_distance')
        self.assertIn('merge by distance done', text, text)
        text, chunks = await self.answer('mesh_cleanup', scene='desk.m3d', object_name='box', operation='melt')
        self.assertEqual(chunks, ())
        self.assertIn('MERGE_BY_DISTANCE', text)
        self.assert_no_warnings(self.kernel)

    async def test_check_settings_live_in_the_scene(self):
        self.two_boxes()
        text, (scene,) = await self.answer('scene_check_settings', scene='desk.m3d', rule='tiny', enabled='false',
                                           surface_angle='45')
        self.assertIn('rule TINY: off', text, text)
        self.assertIn('angle 45', text, text)
        decoded = await self.decoded(scene)
        self.assertFalse(decoded.check.as_dict()['rules']['TINY']['enabled'])
        self.assertEqual(decoded.surfaces.as_dict()['angle'], 45.0)
        text = (await self.answer('scene_check_settings', scene='desk.m3d', rule='OPEN', threshold='0.2'))[0]
        self.assertIn('ratio = 0.2', text, text)
        text, chunks = await self.answer('scene_check_settings', scene='desk.m3d', rule='NOPE', enabled='true')
        self.assertEqual(chunks, ())
        self.assertIn('FLOATING', text)
