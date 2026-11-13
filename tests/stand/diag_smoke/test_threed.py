# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сквозной смоук трёх дверей 3D (требование владельца 12.11): пример `modules/diag_smoke/examples/threed` на
настоящей копии системы. Сценарная модель грузит навык `threed-modeling` и правит сцену тулами (создать, выдавить
грань по имени, касания, картинка, ASCII), скриптами run_python так, как их пишет модель (`import cadquery as cq` —
деталь с отверстием и фаской в STL; `import bpy` — сцена с лампой, материалом и камерой, рендер в PNG), и командой
`blender`. Файлы ложатся в рабочую папку копии.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil

from tests.base import ROOT
from tests.stand.diag_smoke._support import SmokeStandCase

EXAMPLE = os.path.join(ROOT, 'modules', 'diag_smoke', 'examples', 'threed')
FILES = ('part.stl', 'bpy_scene.png', 'bpy_scene.m3d')
KEEP_VARIABLE = 'FMAOS_SMOKE_KEEP'


class ThreeDoorsTest(SmokeStandCase):
    async def test_the_agent_builds_3d_by_tools_scripts_and_the_command(self):
        with open(os.path.join(EXAMPLE, 'scenario.toml'), encoding='utf-8') as stream:
            toml = stream.read()
        with open(os.path.join(EXAMPLE, 'script.ty'), encoding='utf-8') as stream:
            script = stream.read()
        answer = await self.run_scenario(self.scenario('threed', toml, script))
        [folder] = self.run_folders('threed')
        keep = os.environ.get(KEEP_VARIABLE)
        if keep:
            shutil.copytree(folder, os.path.join(keep, os.path.basename(folder)))
        where = f'{answer}\n--- conversation: {os.path.join(folder, "conversation.md")}'
        self.assertIn('SMOKE DONE: missing= errors=0 grants=0', answer, where)
        work = os.path.join(folder, 'workdir')
        missing = [name for name in FILES if not os.path.isfile(os.path.join(work, name))]
        self.assertEqual(missing, [], where)
        with open(os.path.join(work, 'bpy_scene.png'), 'rb') as stream:
            self.assertEqual(stream.read(8), b'\x89PNG\r\n\x1a\n')
        self.assertIn('passed', answer)
