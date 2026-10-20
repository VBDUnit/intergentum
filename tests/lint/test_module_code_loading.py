# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Загрузка кода по пути в модулях (решение архитектора 20.10; навык `modules` §11).

Потребитель волен загружать и исполнять код служебных подпапок других модулей (`.safe_shell/`, `.gui/`, `.search/`).
Поэтому в модулях и их либах разрешена загрузка файла ПО ПУТИ — `importlib.util.spec_from_file_location` и
`module_from_spec`; загрузка ПО ИМЕНИ (`importlib.import_module`, `__import__`) остаётся нарушением — ею обходят
запреты по имени модуля. Загружаемый файл сам под линтером: служебные подпапки модулей линтер проходит. Проверяется на
временном дереве репозитория.
"""
import os
import tempfile

from tests.base import FmaosTestCase
from tools.lint import core, run

HEADER = '# SPDX-License-Identifier: Apache-2.0\n# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)\n'
BY_PATH = ('import importlib.util\n\n\n'
           'def load(path, name):\n'
           '    spec = importlib.util.spec_from_file_location(name, path)\n'
           '    module = importlib.util.module_from_spec(spec)\n'
           '    spec.loader.exec_module(module)\n'
           '    return module\n')
BY_NAME = ('import importlib.util\n\n\n'
           'def load(name):\n'
           '    return importlib.import_module(name), __import__(name)\n')


class ModuleCodeLoadingTest(FmaosTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name

    def write(self, rel, body):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(HEADER + body)

    def dynamic(self, rel):
        unit = core.parse(os.path.join(self.root, rel), rel, core.area_of(rel))
        return sorted(v.line for v in core.check_units([unit], run.ALL_RULES) if v.rule.id == 'dynamic_import')

    def test_loading_by_path_is_allowed_in_modules_and_their_libs(self):
        for rel in ('modules/demo/loader.py', 'modules/demo/lib/demolib/loader.py'):
            with self.subTest(rel=rel):
                self.write(rel, BY_PATH)
                self.assertEqual(self.dynamic(rel), [])

    def test_loading_by_name_is_still_a_violation(self):
        self.write('modules/demo/loader.py', BY_NAME)
        self.assertEqual(self.dynamic('modules/demo/loader.py'), [7, 7])

    def test_whole_importlib_is_still_a_violation(self):
        self.write('modules/demo/loader.py', 'import importlib\n')
        self.assertEqual(self.dynamic('modules/demo/loader.py'), [3])

    def test_kernel_does_not_get_the_exemption(self):
        self.write('kernel/demo/loader.py', BY_PATH)
        self.assertNotEqual(self.dynamic('kernel/demo/loader.py'), [])

    def test_service_subfolders_of_modules_are_linted(self):
        """Загружаемый код `.safe_shell/` и родни сам проходит линтер; прочие скрытые папки — по-прежнему нет."""
        self.write('modules/demo/.safe_shell/command.py', 'import socket\n')
        self.write('modules/demo/main.py', 'X = 1\n')
        self.write('.hidden/stray.py', 'import socket\n')
        units = {unit.rel: unit for unit in core.collect(root=self.root)}
        self.assertIn('modules/demo/.safe_shell/command.py', units)
        self.assertNotIn('.hidden/stray.py', units)
        found = {v.rule.id for v in core.check_units([units['modules/demo/.safe_shell/command.py']], run.ALL_RULES)}
        self.assertIn('outside_world_outside_acts', found)
