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

    async def test_default_countersink_reaches_cad(self):
        await self.catalog_ready()
        script = '''import cadquery as cq
part = cq.Workplane("XY").box(20, 15, 4)
part = part.faces(">Z").workplane().cskHole(2, 4)
print(part.history())
'''
        _, answer = await self.call(script=script, packages='ThreeD')
        text = self.text_of(answer)
        self.assertIn('csk_hole', text, text)
        self.assertNotIn('Error while running', text)

    async def test_coincident_union_reports_refusal_and_keeps_both_parts(self):
        await self.catalog_ready()
        script = '''import cadquery as cq
a = cq.Workplane("XY").box(4, 4, 4)
b = cq.Workplane("XY").box(4, 4, 4)
before = m3d.text(faces=False)
try:
    a.union(b)
except ValueError as error:
    print(str(error))
    print(before == m3d.text(faces=False))
'''
        _, answer = await self.call(script=script, packages='ThreeD')
        output = ''.join(self.script_output(answer, 'stdout'))
        self.assertIn('coincident', output, self.text_of(answer))
        self.assertTrue(output.rstrip().endswith('True'), output)

    async def test_cad_intersection_burnout_reaches_typhon(self):
        await self.catalog_ready()
        self.module_state.SETTINGS.limits.serotonin = 200_000
        script = '''import cadquery as cq
body = cq.Workplane("XY").circle(3).circle(2).extrude(12)
cutter = cq.Workplane("YZ").center(0, 5).circle(1.5).circle(1).extrude(8, both=True)
print("before cut")
body.cut(cutter)
print("after cut")
'''
        _, answer = await self.call(script=script, packages='ThreeD', seconds=20)
        self.assertIn('before cut', ''.join(self.script_output(answer, 'stdout')))
        self.assertIs(self.meta_of(answer, 'typhon_heavy.stopped_by_guard'), True, self.text_of(answer))
        notes = self.notifications(self.kernel, code='typhon_heavy.script_stopped')
        self.assertTrue(any(note.payload['kind'] == 'burnout' for note in notes), notes)
