# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Вызов CAD-тула из ленты с настоящим распознавателем, пересылкой и пулом 3D."""
import importlib
import os
import shutil

from kernel.entities.chunks import BinaryChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests._support.waiting import CHILD_DEADLINE
from tests.base import ROOT
from tests.stand.recognizer._support import RecognizerStandCase, TESTER

TOOL = 'cad_create_part'
MODULES = ('graphics3d', 'recognizer', 'forwarding')


class CadCreatePartStand(RecognizerStandCase):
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
        scene = self.m3d.Scene()
        self.masks.blender.create_object(scene, 'CUBE', name='part', size=2)
        self.source = self.attach('fixture', self.m3d.encode_m3d(scene))

    def attach(self, name, data):
        chunk = self.acts.kernel_create_binary_chunk_from_bytes_atomic(
            data, type_hint='model/x-m3d', extension='m3d', identifier=new_identifier_with_custom_tail(ChunkId, name))
        with as_module(TESTER):
            self.acts.kernel_add_message_atomic(self.agent_id, Message((chunk,), author=self.root))
        return chunk

    async def call(self, **arguments):
        with as_module(TESTER):
            text = self.kernel.kernel_generate_tool_call_text_atomic(TOOL, tuple(arguments.items()))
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
        self.assertEqual(self.meta_of(result).get('recognizer.tool'), TOOL)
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
        answer = await self.call(scene=self.source.visible_name, name='  part  ',
                                 location='[1, 2, 3]', rotation='[0.15, -0.2, 0.3]')
        new_version, = [chunk for chunk in answer.chunks if isinstance(chunk, BinaryChunk)]
        self.assertEqual(new_version.visible_name, 'fixture (2).m3d')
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

        answer = await self.call(scene=new_version.visible_name)
        latest, = [chunk for chunk in answer.chunks if isinstance(chunk, BinaryChunk)]
        self.assertIn('created part.002 (empty CAD part)', self.text_of(answer))
        result = await self.decoded(latest)
        self.assertEqual({node.name for node in self.masks.mask_nodes(result)}, {'part', 'part.001', 'part.002'})
        self.assert_no_warnings(self.kernel)

    async def test_bad_vector_is_explained_without_a_scene_version(self):
        self.right(self.agent_id, TOOL)
        answer = await self.call(scene=self.source.visible_name, location='[1, 2]')
        self.assertIn('location: three numbers', self.text_of(answer))
        self.assertFalse(any(isinstance(chunk, BinaryChunk) for chunk in answer.chunks))
        self.assert_no_warnings(self.kernel)

    async def test_missing_right_and_failing_scene_constraint_refuse_the_call(self):
        answer = await self.call(scene=self.source.visible_name)
        self.assertTrue(self.meta_of(answer).get('recognizer.refused'))
        self.assertFalse(any(isinstance(chunk, BinaryChunk) for chunk in answer.chunks))

        self.right(self.agent_id, TOOL, extra=(
            'arguments:\n  scene:\n    constraint: |\n      assert: str.starts_with\n      prefix: allowed\n'))
        answer = await self.call(scene=self.source.visible_name)
        self.assertIn('scene', self.text_of(answer))
        self.assertIn('failed', self.text_of(answer))
        self.assertFalse(any(isinstance(chunk, BinaryChunk) for chunk in answer.chunks))
