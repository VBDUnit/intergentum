# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Поставка CAD-навыка, его анонс и выдача прав штатному worker."""
import importlib
import math
import shutil
from pathlib import Path

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.message import Message
from tests._support.waiting import CHILD_DEADLINE
from tests.contract.kernel.tools_manager._support import A
from tests.stand.skills._support import COPIES, SkillsStandCase, as_module

SKILL = 'threed-cad'


class CadSkillStand(SkillsStandCase):
    COPIES = COPIES + ('graphics3d', 'basic_tools', 'typhon_light', 'typhon_heavy', 'safe_shell', 'forwarding')
    TABLE = {name: {'critical': True} for name in COPIES}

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

    async def test_stock_worker_loads_and_uses_the_cad_skill(self):
        await self.wait_skill(SKILL)
        skill = self.catalog().find(SKILL)
        self.assertEqual(skill.module, 'graphics3d')
        self.assertIn('dimensioned parts', skill.description)
        draft = Path(self.workspace) / SKILL
        shutil.copytree(skill.folder, draft)
        result = await self.tool(self.agent(), 'check_skill', (('path', str(draft)),))
        self.assertIn('No problems found', result.text)

        # Оценка токенов бутафорским инференсом превышает бюджет worker и без CAD-навыка.
        self.allow_loud('roles.grouping_overflow')
        # На стенде навыков инференс бутафорский. Регистрация нужна для сборки штатной роли.
        self.register(self.kernel, 'finish_task', arguments=(A('answer'), A('attachments', 'chunks', optional=True)))
        worker = self.agent()
        await self.call_module_async('roles', 'roles_set', worker, 'worker')
        feeds = self.acts.kernel_get_feed_snapshot_non_atomic(worker).messages
        rights = [chunk.text for message in feeds if any(key.name == 'type' and value == 'tool'
                                                          for key, value in message.meta)
                  for chunk in message.chunks if isinstance(chunk, TextChunk)]
        self.assertTrue(any(SKILL in right and 'dimensioned parts' in right for right in rights))
        self.assertFalse(self.allowed(worker, 'cad_create_part', {'scene': 'plate.m3d'}))

        answer = await self.call_from_feed(worker, 'load_skill', skill_name=SKILL)
        text = ''.join(chunk.text for chunk in answer.chunks if isinstance(chunk, TextChunk))
        self.assertIn(f'Skill {SKILL} loaded.', text)
        self.assertNotIn('tool-grants', text)
        names = {grant.tool for grant in self.grants_of(worker) if not grant.deny}
        self.assertTrue({'cad_create_part', 'cad_sketch', 'cad_extrude', 'cad_hole'} <= names)
        self.assertFalse(self.allowed(worker, 'create_object', {'scene': 'plate.m3d', 'type': 'CUBE'}))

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
            answer = await self.call_from_feed(worker, tool, scene=scene.visible_name, **arguments)
            files = [chunk for chunk in answer.chunks if isinstance(chunk, BinaryChunk)]
            self.assertEqual(len(files), 2 if tool == 'cad_sketch' else 1, answer.chunks)
            scene, = [chunk for chunk in files if chunk.visible_name.endswith('.m3d')]
        micro3d = importlib.import_module('modules.graphics3d.lib.micro3d')
        restored = micro3d.decode_m3d(bytes(await scene.read_all_async())).scene
        plate = next(node for node in restored.iter_nodes() if node.name == 'plate')
        measure = restored.measure(plate)
        self.assertTrue(measure.closed)
        self.assertAlmostEqual(measure.volume, 3600 - 2 * (24 + 32 / 3) * math.pi, delta=2)

        preview = await self.call_from_feed(worker, 'get_viewport_screenshot', scene=scene.visible_name,
                                            views='sides', level='SURFACE', markup='true', max_size='320')
        frame, = [chunk for chunk in preview.chunks if isinstance(chunk, BinaryChunk)]
        self.assertEqual(frame.type_hint, 'image/bgra8')
        self.assertTrue(frame.meta.find_visible('images.raw')[0])
        self.assertTrue(frame.meta.find_visible('graphics3d.manifest')[1])

        exported = await self.call_from_feed(worker, 'export_model', scene=scene.visible_name,
                                             object_name='plate', format='stl')
        self.assertTrue(any(isinstance(chunk, BinaryChunk) and chunk.visible_name.endswith('.stl')
                            for chunk in exported.chunks), exported.chunks)
