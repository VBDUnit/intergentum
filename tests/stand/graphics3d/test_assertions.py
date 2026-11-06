# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения модуля трёхмерной графики на стенде (арх §11): `scene.is_content` — по байтам, не по подсказке;
фильтр по расширениям; не сцена — причина словами; шапки мало — третий исход, не «ложь».

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.rules import CheckContext
from tests.stand.graphics3d._support import Graphics3dStandCase


class AssertionStand(Graphics3dStandCase):
    def tree(self, spec):
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)

    def check(self, spec, argument):
        return self.tree(spec).check(argument, CheckContext(reason_depth=-1, language='en'))

    async def test_recognition_by_bytes_not_by_hint(self):
        lying = self.chunk(self.encoded('stl'), 'image/png', 'png')
        self.assertIs(self.check({'assert': 'scene.is_content'}, lying), True)
        self.assertIs(self.check({'assert': 'scene.is_content', 'format': ['stl', 'glb']}, lying), True)
        self.assertIn('wanted: glb', str(self.check({'assert': 'scene.is_content', 'format': ['glb']}, lying)))

    async def test_not_a_scene_says_why(self):
        text = self.chunk(b'hello world', 'model/stl', 'stl')
        self.assertIn('is not a 3D scene', str(self.check({'assert': 'scene.is_content'}, text)))

    async def test_prose(self):
        tree = self.tree({'assert': 'scene.is_content', 'format': ['glb']})
        self.assertIn('glb', tree.prose('ru'))
        self.assertIn('3D scene', tree.prose('en'))
