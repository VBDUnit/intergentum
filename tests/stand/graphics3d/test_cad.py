# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вызов CAD-тула из ленты с настоящим распознавателем, пересылкой и пулом 3D."""
import importlib
import math
import os
import shutil

from kernel.entities.chunks import BinaryChunk
from kernel.entities.message import Message
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests._support.waiting import CHILD_DEADLINE
from tests.base import ROOT
from tests.stand.recognizer._support import RecognizerStandCase, TESTER

TOOL = 'cad_create_part'
MODULES = ('graphics3d', 'recognizer', 'forwarding')


class CadToolsStand(RecognizerStandCase):
    def load_modules(self):
        folder = self.tmp_dir('graphics3d-cad-')
        for name in MODULES:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        load_modules(self.kernel, folder, {name: {'critical': True} for name in MODULES})

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addAsyncCleanup(self.kernel.multimodal.shutdown_pool_async, emergency=True)
        self.m3d = importlib.import_module('modules.graphics3d.lib.micro3d')
        self.masks = importlib.import_module('modules.graphics3d.lib.micro3d_masks')
        self.agent_id = self.agent()
        self.granted = set()
        scene = self.m3d.Scene()
        self.masks.blender.create_object(scene, 'CUBE', name='part', size=2)
        self.source = self.attach('fixture', self.m3d.encode_m3d(scene))

    def attach(self, name, data):
        chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
            data, type_hint='model/x-m3d', extension='m3d', id_tail=name)
        with as_module(TESTER):
            self.acts.kernel_add_message_atomic(self.agent_id, Message((chunk,), author=self.root))
        return chunk

    async def call(self, tool=TOOL, /, **arguments):
        with as_module(TESTER):
            text = self.kernel.kernel_generate_tool_call_text_atomic(tool, tuple(arguments.items()))
        call_id = self.say(self.agent_id, text)

        def filled_slot():
            messages = self.feed(self.agent_id)
            position = next(i for i, message in enumerate(messages) if message.id == call_id)
            if position + 1 < len(messages):
                slot = messages[position + 1]
                if self.meta_of(slot).get('answer') and slot.chunks:
                    return slot
            return None

        self.assertTrue(await self.wait_for(filled_slot, CHILD_DEADLINE),
                        [self.text_of(message) for message in self.feed(self.agent_id)])
        result = filled_slot()
        self.assertEqual(self.meta_of(result).get('recognizer.tool'), tool)
        return result

    async def decoded(self, chunk):
        return self.m3d.decode_m3d(bytes(await chunk.read_all_async())).scene

    async def test_new_versions_keep_existing_objects_and_store_cad_pose_and_planes(self):
        info = self.tools.kernel_get_tool_info_atomic(TOOL)
        self.assertEqual(info.group, 'scene_cad')
        self.assertEqual(info.default_timeout, 600)
        self.assertTrue(info.external)
        self.assertFalse(info.required)
        self.assertEqual([(arg.name, arg.kind, arg.optional) for arg in info.arguments], [
            ('scene', 'text', False), ('name', 'text', True),
            ('location', 'text', True), ('rotation', 'text', True),
        ])
        self.right(self.agent_id, TOOL)
        answer = await self.call(scene=self.source.attachment_reference, name='  part  ',
                                 location='[1, 2, 3]', rotation='[0.15, -0.2, 0.3]')
        new_version, = [chunk for chunk in answer.chunks if isinstance(chunk, BinaryChunk)]
        self.assertEqual(new_version.visible_name, 'fixture.m3d')
        self.assertNotEqual(new_version.id, self.source.id)
        self.assertIn('created part.001 (empty CAD part)', self.text_of(answer))
        original = await self.decoded(self.source)
        result = await self.decoded(new_version)
        self.assertEqual([node.name for node in self.masks.mask_nodes(original)], ['part'])
        nodes = {node.name: node for node in self.masks.mask_nodes(result)}
        self.assertEqual(set(nodes), {'part', 'part.001'})
        self.assertEqual(self.masks.blender.object_type(nodes['part']), 'CUBE')
        self.assertAlmostEqual(result.measure(nodes['part']).volume, 8)
        part = nodes['part.001']
        self.assertIsInstance(part.payload, self.m3d.CADBody)
        self.assertEqual(part.payload.features(), [])
        self.assertEqual(set(part.payload.body().planes), {'XY', 'XZ', 'YZ'})
        pose = self.masks.blender.pose_of(result, part)
        self.assertEqual(pose['location'], (1, 2, 3))
        for actual, expected in zip(pose['rotation_euler'], (0.15, -0.2, 0.3)):
            self.assertAlmostEqual(actual, expected, places=9)

        answer = await self.call(scene=new_version.attachment_reference)
        latest, = [chunk for chunk in answer.chunks if isinstance(chunk, BinaryChunk)]
        self.assertIn('created part.002 (empty CAD part)', self.text_of(answer))
        result = await self.decoded(latest)
        self.assertEqual({node.name for node in self.masks.mask_nodes(result)}, {'part', 'part.001', 'part.002'})
        self.assert_no_warnings(self.kernel)

    async def test_bad_vector_is_explained_without_a_scene_version(self):
        self.right(self.agent_id, TOOL)
        answer = await self.call(scene=self.source.attachment_reference, location='[1, 2]')
        self.assertIn('location: three numbers', self.text_of(answer))
        self.assertFalse(any(isinstance(chunk, BinaryChunk) for chunk in answer.chunks))
        self.assert_no_warnings(self.kernel)

    async def test_missing_right_and_failing_scene_constraint_refuse_the_call(self):
        answer = await self.call(scene=self.source.attachment_reference)
        self.assertTrue(self.meta_of(answer).get('recognizer.refused'))
        self.assertFalse(any(isinstance(chunk, BinaryChunk) for chunk in answer.chunks))

        self.right(self.agent_id, TOOL, extra=(
            'arguments:\n  scene:\n    constraint: |\n      assert: str.starts_with\n      prefix: allowed\n'))
        answer = await self.call(scene=self.source.attachment_reference)
        self.assertIn('scene', self.text_of(answer))
        self.assertIn('failed', self.text_of(answer))
        self.assertFalse(any(isinstance(chunk, BinaryChunk) for chunk in answer.chunks))

    async def edit(self, tool, source, **arguments):
        self.right_if_needed(tool)
        answer = await self.call(tool, scene=source.attachment_reference, **arguments)
        files = {chunk.extension: chunk for chunk in answer.chunks if isinstance(chunk, BinaryChunk)}
        self.assertIn('m3d', files, self.text_of(answer))
        return files, self.text_of(answer)

    def right_if_needed(self, tool):
        if tool not in self.granted:
            self.right(self.agent_id, tool)
            self.granted.add(tool)

    async def new_cad_part(self):
        files, _ = await self.edit(TOOL, self.source, name='cad')
        return files['m3d']

    async def cad_body(self, source):
        scene = await self.decoded(source)
        node = next(node for node in self.masks.mask_nodes(scene) if node.name == 'cad')
        return scene, node, node.payload.body()

    async def plate(self):
        part = await self.new_cad_part()
        files, _ = await self.edit('cad_sketch', part, part='cad', name='profile',
                                   entities='- type: rect\n  center: [0, 0]\n  width: 30\n  height: 20')
        files, _ = await self.edit('cad_extrude', files['m3d'], part='cad', sketch='profile',
                                   depth='6', name='base')
        return files['m3d']

    async def test_sketch_svg_and_open_profile_refusal(self):
        part = await self.new_cad_part()
        files, text = await self.edit('cad_sketch', part, part='cad', name='open',
                                      entities='- type: line\n  a: [0, 0]\n  b: [10, 0]')
        self.assertIn('gaps: 2', text)
        self.assertTrue(bytes(await files['svg'].read_all_async()).startswith(b'<svg'))
        version = files['m3d']
        self.right_if_needed('cad_extrude')
        answer = await self.call('cad_extrude', scene=version.attachment_reference, part='cad', sketch='open', depth='6')
        self.assertIn('not closed', self.text_of(answer).lower())
        self.assertFalse(any(isinstance(chunk, BinaryChunk) for chunk in answer.chunks))
        _, _, body = await self.cad_body(version)
        self.assertTrue(body.is_empty())
        self.assertIn('open', body.sketches)

        files, text = await self.edit('cad_sketch', part, part='cad', name='arc',
                                      entities='- type: arc\n  center: [0, 0]\n  radius: 3\n  start: 0\n  end: 180'
                                               '\n- type: polyline\n  points: [[-3, 0], [3, 0]]')
        self.assertIn('contour 0: area', text)
        _, _, body = await self.cad_body(files['m3d'])
        self.assertEqual(len(body.sketches['arc'].entities), 2)

        files, text = await self.edit('cad_sketch', part, part='cad', name='crossed',
                                      entities='- type: polygon\n  points: [[0, 0], [3, 3], [0, 3], [3, 0]]')
        self.assertIn('intersections: 1', text)
        answer = await self.call('cad_extrude', scene=files['m3d'].attachment_reference, part='cad',
                                 sketch='crossed', depth='6')
        self.assertIn('crosses itself', self.text_of(answer))
        self.assertFalse(any(isinstance(chunk, BinaryChunk) for chunk in answer.chunks))

    async def test_patterns_replay_and_reverse_extrusion_keeps_holes_and_tags(self):
        part = await self.new_cad_part()
        spec = '''- type: rect
  center: [0, 0]
  width: 30
  height: 20
- type: linear_array
  count: 2
  step: [8, 0]
  entities:
    - type: circle
      center: [-4, 0]
      radius: 2
- type: polar_array
  center: [0, 0]
  count: 2
  entities:
    - type: line
      a: [0, 2]
      b: [2, 2]
      construction: true
- type: mirror
  axis: y
  entities:
    - type: arc
      a: [1, 1]
      b: [2, 2]
      c: [3, 1]
      construction: true
- type: slot
  a: [-2, -5]
  b: [2, -5]
  width: 2
  construction: true'''
        files, text = await self.edit('cad_sketch', part, part='cad', name='stock', entities=spec)
        self.assertIn('holes 2', text)
        self.assertIn('7 construction', text)
        files, _ = await self.edit('cad_extrude', files['m3d'], part='cad', sketch='stock', depth='6',
                                   direction='-1', contours='only: 0', name='plate')
        scene, node, body = await self.cad_body(files['m3d'])
        self.assertEqual(self.m3d.brep_validate(body.brep), [])
        self.assertAlmostEqual(scene.measure(node).volume, 3600 - 2 * math.pi * 4 * 6, delta=2)
        zs = [vertex.point.z for vertex in body.brep.all_vertices()]
        self.assertAlmostEqual(min(zs), -6)
        self.assertAlmostEqual(max(zs), 0)
        self.assertEqual(len(self.m3d.faces(name='plate.end').all(body)), 1)

    async def test_face_sketch_add_cut_and_through_cut(self):
        plate = await self.plate()
        for mode, depth, through, expected in (('ADD', '2', 'false', 3650),
                                               ('CUT', '2', 'false', 3550),
                                               ('CUT', None, 'true', 3450)):
            with self.subTest(mode=mode, through=through):
                files, _ = await self.edit('cad_sketch', plate, part='cad', name='inset', face='name: base.end',
                                           entities='- type: rect\n  center: [0, 0]\n  width: 5\n  height: 5')
                args = {'depth': depth} if depth is not None else {}
                files, _ = await self.edit('cad_extrude', files['m3d'], part='cad', sketch='inset', mode=mode,
                                           through=through, name='change', **args)
                scene, node, body = await self.cad_body(files['m3d'])
                self.assertEqual(self.m3d.brep_validate(body.brep), [])
                self.assertAlmostEqual(scene.measure(node).volume, expected, places=5)
        files, _ = await self.edit('cad_sketch', plate, part='cad', name='flush', face='base.end',
                                   entities='- type: rect\n  center: [0, 0]\n  width: 30\n  height: 20')
        for mode, expected in (('ADD', 4800), ('CUT', 2400)):
            with self.subTest(flush=mode):
                output, _ = await self.edit('cad_extrude', files['m3d'], part='cad', sketch='flush',
                                            depth='2', mode=mode)
                scene, node, body = await self.cad_body(output['m3d'])
                self.assertEqual(self.m3d.brep_validate(body.brep), [])
                self.assertAlmostEqual(scene.measure(node).volume, expected, places=5)
        # CUT reverses the positive normal. Explicitly reversing it again
        # places the cutter in the air with only a shared contact patch.
        answer = await self.call('cad_extrude', scene=files['m3d'].attachment_reference, part='cad',
                                 sketch='flush', depth='2', mode='CUT', direction='-1')
        self.assertIn('NO_EFFECT', self.text_of(answer))
        self.assertFalse(any(isinstance(chunk, BinaryChunk) for chunk in answer.chunks))
        scene, node, _ = await self.cad_body(files['m3d'])
        self.assertAlmostEqual(scene.measure(node).volume, 3600, places=5)

    async def test_hole_variants_and_invalid_input(self):
        plate = await self.plate()
        for options, expected in (({}, 3600 - 24 * math.pi),
                                  ({'depth': '3'}, 3600 - 12 * math.pi),
                                  ({'counterbore': '8 2'}, 3600 - 48 * math.pi),
                                  ({'countersink': '8 90'}, 3600 - (24 + 32 / 3) * math.pi)):
            with self.subTest(options=options):
                files, _ = await self.edit('cad_hole', plate, part='cad', face='base.end', points='0 0',
                                           diameter='4', name='drill', **options)
                scene, node, body = await self.cad_body(files['m3d'])
                self.assertEqual(self.m3d.brep_validate(body.brep), [])
                self.assertAlmostEqual(scene.measure(node).volume, expected, delta=2)
        for face, points, options, text in (
                ('absent', '0 0', {}, 'found no face'),
                ('base.end', '100 0', {}, 'outside'),
                ('base.end', '0 0', {'countersink': '8 82'}, '90-degree included cone angle')):
            with self.subTest(face=face, points=points, options=options):
                answer = await self.call('cad_hole', scene=plate.attachment_reference, part='cad', face=face,
                                         points=points, diameter='4', **options)
                self.assertIn(text, self.text_of(answer))
                self.assertFalse(any(isinstance(chunk, BinaryChunk) for chunk in answer.chunks))
        scene, node, body = await self.cad_body(plate)
        self.assertAlmostEqual(scene.measure(node).volume, 3600)

    async def test_hole_uses_reported_part_local_frame(self):
        plate = await self.plate()
        rotated, _ = await self.edit('modify_object', plate, object_name='cad', rotation='[0.4, 0.2, 0.1]')
        source = rotated['m3d']
        self.right_if_needed('get_object_info')
        query = dict(scene=source.attachment_reference, object_name='cad')
        report = self.text_of(await self.call('get_object_info', **query, face='normal: [0, 0, 1]'))
        self.assertIn('base.end', report)
        self.assertIn('O=(0.0, 0.0, 6.0)', report)
        self.assertIn('u range [-15, 15]', report)
        self.assertIn('v range [-10, 10]', report)
        files, _ = await self.edit('cad_hole', source, part='cad', face='base.end',
                                   points='4 2', diameter='2', name='probe')
        _, _, body = await self.cad_body(files['m3d'])
        wall = self.m3d.faces(name='probe.wall').one(body)
        self.assertAlmostEqual(wall.surface.origin.x, 4)
        self.assertAlmostEqual(wall.surface.origin.y, 2)
        refusal = await self.call('cad_hole', scene=source.attachment_reference, part='cad', face='base.end',
                                  points='40 2', diameter='2')
        self.assertIn('u range [-15, 15]', self.text_of(refusal))
        ambiguous = await self.call('get_object_info', **query, face='surface: plane')
        self.assertNotIn('u range', self.text_of(ambiguous))

    async def test_second_hole_failure_returns_no_scene_version(self):
        plate = await self.plate()
        self.right_if_needed('cad_hole')
        answer = await self.call('cad_hole', scene=plate.attachment_reference, part='cad', face='base.end',
                                 points='0 0\n14 0', diameter='4', countersink='8 90', name='batch')
        self.assertIn('hole edge on the face not found for the countersink', self.text_of(answer))
        self.assertFalse(any(isinstance(chunk, BinaryChunk) for chunk in answer.chunks))
        scene, node, body = await self.cad_body(plate)
        self.assertEqual(len(node.payload.features()), 2)
        self.assertEqual(len(self.m3d.faces(name='base.end').all(body)), 1)
        self.assertAlmostEqual(scene.measure(node).volume, 3600)

    async def test_two_flange_bracket_through_the_cad_tools(self):
        part = await self.new_cad_part()
        files, _ = await self.edit('cad_sketch', part, part='cad', name='angle', plane='XZ',
                                   entities='- type: polygon\n  points: [[0, 0], [80, 0], [80, 3], [3, 3], '
                                            '[3, 50], [0, 50]]')
        files, _ = await self.edit('cad_extrude', files['m3d'], part='cad', sketch='angle', depth='15', name='base')
        scene, node, _ = await self.cad_body(files['m3d'])
        self.assertAlmostEqual(scene.measure(node).volume, 5715)
        files, _ = await self.edit('cad_hole', files['m3d'], part='cad', face='base.side_2', name='first',
                                   points='-26.5 0\n-1.5 0\n23.5 0', diameter='4.2', countersink='8 90')
        files, _ = await self.edit('cad_hole', files['m3d'], part='cad', face='base.side_5', name='second',
                                   points='0 13\n0 0\n0 -13', diameter='4.2', countersink='8 90')
        scene, node, body = await self.cad_body(files['m3d'])
        self.assertEqual(self.m3d.brep_validate(body.brep), [])
        self.assertEqual(len(self.m3d.faces(surface='cone').all(body)), 6)
        self.assertAlmostEqual(scene.measure(node).volume, 5279.63, delta=3)
