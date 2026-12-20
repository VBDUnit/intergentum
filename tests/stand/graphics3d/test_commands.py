# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Команда оболочки модуля трёхмерной графики (арх §7 `.safe_shell`): `blender` — маска сборки Blender 4.2 без Python в
настоящей безопасной оболочке: версия и справка; скрипт `-P` / `--python-expr` — «Python is not available» с рецептом
«тот же скрипт — в инструмент кода»; файл модели на входе — «File format is not supported» с рецептом импорта; `.blend`
— отказ с рецептом `.m3d`. Случаи — из поставки команды (тесты автора через хост SafeShell).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from kernel.launch_config import LaunchConfiguration
from tests.base import ROOT
from tests._support.module_packages import load_modules
from tests.stand.safe_shell import _support as shell_support
from tests.stand.safe_shell._support import ShellStandCase

GRAPHICS = 'graphics3d'
_SET = []
#: Строка → (код выхода, кусок вывода) — случаи автора команды.
CASES = (
    ('blender --version', 0, 'Blender 4.2.0'),
    ('blender -v | head -1', 0, 'Blender 4.2.0'),
    ('blender --help | head -2', 0, 'Usage'),
    ('blender -b -P {work}/scene.py', 1, 'code tool'),
    ('blender -b --python {work}/scene.py -- --out x.png', 1, 'code tool'),
    ("blender --background --factory-startup --python-expr 'import bpy'", 1, 'code tool'),
    ('blender -b -noaudio -P {work}/scene.py', 1, 'code tool'),
    ('blender -b {work}/model.glb -o out_ -F PNG -f 1', 1, 'import_scene.gltf'),
    ('blender -b {work}/body.sat', 1, 'm3d.import_file'),
    ('blender -b {work}/scene.blend -f 1', 1, '.m3d'),
)


def module_set():
    """Набор этого стенда: безопасная оболочка и модуль трёхмерной графики (своя папка на процесс тестов)."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-graphics3d-shell-')
        atexit.register(shutil.rmtree, folder, True)
        for name in (shell_support.MODULE, GRAPHICS):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class BlenderCommandStand(ShellStandCase):
    async def asyncSetUp(self):
        await super(ShellStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('settings-')))
        load_modules(self.kernel, module_set(),
                     {shell_support.MODULE: {'critical': True}, GRAPHICS: {'critical': False}})
        self.room_id, self.root = self.room(self.kernel)
        self.module = importlib.import_module(f'modules.{shell_support.MODULE}.main')
        self.module_state = importlib.import_module(f'modules.{shell_support.MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def test_blender_joins_the_shell(self):
        self.assertIn('blender', set(self.module_state.COMMANDS))
        self.assertEqual(self.notifications(self.kernel, 'safe_shell.command_load_failed'), ())
        self.assertEqual(self.notifications(self.kernel, 'safe_shell.command_conflict'), ())

    async def test_cases_of_the_command_author(self):
        for name, data in (('scene.py', b'import bpy\n'), ('model.glb', b'glTF'), ('scene.blend', b'BLENDER'),
                           ('body.sat', b'700 0 1 0\n')):
            self.put(name, data)
        for line, code, piece in CASES:
            line = line.format(work=self.work)
            with self.subTest(line=line):
                text = self.text_of(await self.call(line, 'blender, head', paths=f'{self.work} rw'))
                self.assertIn(f'[exit code: {code}]', text, text)
                self.assertIn(piece, text, text)

    async def test_file_hints_match_available_readers(self):
        for ext, method in (('obj', 'm3d.import_file'), ('dxf', 'm3d.import_file'), ('fbx', 'Convert to GLB')):
            name = 'part.' + ext
            self.put(name, b'file')
            text = self.text_of(await self.call(f'blender -b {self.work}/{name}', 'blender', paths=f'{self.work} rw'))
            self.assertIn('[exit code: 1]', text)
            self.assertIn(method, text)
            self.assertNotIn('import_scene.gltf', text)

    async def test_cad_inputs_point_to_their_own_loaders(self):
        m = importlib.import_module(f'modules.{GRAPHICS}.lib.micro3d')
        scene = m.Scene(unit=.001)
        scene.add_body(m.CADBody(stack=[
            m.SketchFeature("sk", entities=m.rect(0, 0, 40, 30)),
            m.Extrude(10, name="base"),
            m.Hole(m.faces(name="base.end"), [(0, 0)], 4)]), name="plate")
        sat = m.encode_sat(scene)
        for ext, data, method in (('sat', sat.files[sat.main], 'm3d.import_file'),
                                  ('m3d', m.encode_m3d(scene), 'm3d.load')):
            with self.subTest(ext=ext):
                name = 'plate.' + ext
                self.put(name, data)
                text = self.text_of(await self.call(f'blender {self.work}/{name}', 'blender', paths=f'{self.work} rw'))
                self.assertIn('[exit code: 1]', text, text)
                self.assertIn(method + '(', text, text)
                with open(os.path.join(self.work, name), 'rb') as src:
                    self.assertEqual(src.read(), data)
