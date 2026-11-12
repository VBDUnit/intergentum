# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь скриптов модуля трёхмерной графики (арх §7 `.facades`): фасад ThreeD в настоящей песочнице TyphonHeavy —
каталог его находит, скрипт строит деталь маской CadQuery и читает сцену текстом родным циклом `m3d`; либа в воркере
— пакет модуля под своим именем, с дверью шрифтов.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import shutil
import tempfile

from kernel.launch_config import LaunchConfiguration
from tests.base import ROOT
from tests._support.module_packages import load_modules
from tests.stand.typhon_heavy._support import MODULE as HEAVY, HeavyStandCase

GRAPHICS = 'graphics3d'
_SET = []


def module_set():
    """Набор этого стенда: TyphonHeavy и модуль трёхмерной графики (своя папка на процесс тестов)."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-graphics3d-facade-')
        atexit.register(shutil.rmtree, folder, True)
        for name in (HEAVY, GRAPHICS):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class FacadeStand(HeavyStandCase):
    async def asyncSetUp(self):
        await super(HeavyStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('settings-')))
        load_modules(self.kernel, module_set(), {HEAVY: {'critical': True}, GRAPHICS: {'critical': False}})
        self.room_id, self.root = self.room(self.kernel)
        import importlib
        self.module_state = importlib.import_module(f'modules.{HEAVY}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def test_catalog_has_three_d_with_mask_sections(self):
        catalog = await self.catalog_ready()
        package = catalog.find('ThreeD')
        self.assertIsNotNone(package, catalog.names())
        sections = {name for name, _ in package.groups}
        self.assertTrue({'cq_view', 'cq_edit', 'bpy_view', 'bpy_edit', 'trimesh_view', 'trimesh_edit'} <= sections,
                        sections)

    async def test_script_builds_a_part_and_reads_the_scene(self):
        await self.catalog_ready()
        script = 'import cadquery as cq\npart = cq.Workplane("XY").box(2, 1, 0.5)\nm3d.text()'   # как пишет модель
        _, answer = await self.call(script=script, packages='ThreeD', seconds=300)
        text = self.text_of(answer)
        self.assertNotIn('Error', text.split('\n')[0], text)
        self.assertIn("box", text.lower(), text)
