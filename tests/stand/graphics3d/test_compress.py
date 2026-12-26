# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дополнение модуля трёхмерной графики к политике сжатия на стенде (арх §6.3; решение владельца 05.11): со стоковой
политикой старые версии каждой сцены («scene.m3d», «scene (2).m3d») становятся картинкой видов, последняя версия каждой
сцены и независимая одноимённая сцена остаются файлами.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib

from kernel.entities.meta import AREA_SEMILOCAL
from kernel.entities.message import Message
from tests.stand.compress._support import CompressStandCase, code

GRAPHICS = 'graphics3d'


class SceneVersionsStand(CompressStandCase):
    EXTRA = (GRAPHICS,)

    def scene_bytes(self, size):
        m3d = importlib.import_module(f'modules.{GRAPHICS}.lib.micro3d')
        scene = m3d.Scene()
        scene.add_box(name='part', width=size, height=1, depth=1)
        return m3d.encode_m3d(scene)

    def version(self, tail, size):
        chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            self.scene_bytes(size), type_hint='model/x-m3d', extension='m3d',
            id_tail=tail)
        return Message((chunk,))

    async def test_older_versions_become_views_and_the_latest_stays(self):
        m3d = importlib.import_module(f'modules.{GRAPHICS}.lib.micro3d')
        scene = m3d.decode_m3d(self.scene_bytes(2)).scene
        result = m3d.encode_sat(scene)
        exchanges = tuple(Message((self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            result.files[result.main], type_hint='model/x-sat', extension='sat',
            id_tail=name),))
            for name in ('exchange', 'exchange (2)'))
        messages = (self.version('scene', 1), self.version('scene', 2), self.version('scene (2)', 3),
                    self.version('scene (3)', 4), *exchanges)
        first = messages[0].chunks_non_atomic()[0]
        for message in messages[2:4]:
            message.chunks_non_atomic()[0].meta.set(AREA_SEMILOCAL, 'graphics3d.version_root', first.id.value)
        policy = {'meta': {'name': 'scenes'}, 'extensible': True,
                  'targets': [{'meta': {'name': 'scenes'}, 'chunk_assertion': {'assert': 'scene.is_content'},
                               'analyzer': 'analyzer_any_constant', 'parameters': {'value': 1},
                               'aggregator': {'kind': 'SUM'}, 'target_value': 4}],
                  'phases': [{'meta': {'name': 'one'}, 'max_iterations': 2, 'max_useless_iterations': 1,
                              'actions': []}]}
        out, report = await code('public.api').compress_messages(messages, policy)
        self.assertTrue(report['success'], report)
        kinds = [[chunk.type_hint for chunk in message.chunks_non_atomic()] for message in out]
        names = [[chunk.visible_name for chunk in message.chunks_non_atomic()] for message in out]
        self.assertEqual(kinds[0][0], 'image/bgra8', names)                    # scene.m3d → виды
        self.assertEqual(names[1], ['scene.m3d'], 'независимая одноимённая сцена не устаревает')
        self.assertEqual(kinds[2][0], 'image/bgra8', names)                    # scene (2).m3d → виды
        self.assertEqual(names[3], ['scene (3).m3d'], 'последняя версия scene — файлом')
        self.assertEqual(names[4:], [['exchange.sat'], ['exchange (2).sat']])
        self.assertEqual(kinds[4:], [['model/x-sat'], ['model/x-sat']])
        found, of = out[0].chunks_non_atomic()[0].meta.find_visible('graphics3d.views_of')
        self.assertEqual((found, of), (True, 'scene.m3d'))
