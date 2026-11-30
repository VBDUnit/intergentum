# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Свои библиотеки против чужих (решение владельца 27.10; признак — `tools/own_libs.py`).

Своя библиотека — папка `modules/<модуль>/lib/<имя>/` с паспортом `LIB.toml`: её импорт по короткому имени не
сторонний (файлы служебных подпапок исполняются в чужих процессах, где она в пути импорта). Чужая — нарушение
`third_party_import`, пока владелец не внёс её в перечень разрешённых. Инструмент заголовков обходит служебные подпапки
модулей и свои библиотеки, чужие не трогает; у роли заголовок — YAML-комментарием внутри шапки. Проверяется на временном
дереве репозитория.
"""
import importlib.util
import os
import tempfile

from tests.base import FmaosTestCase, ROOT
from tools import own_libs
from tools.lint import core, run

HEADER = '# SPDX-License-Identifier: Apache-2.0\n# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)\n'


def header_tool():
    spec = importlib.util.spec_from_file_location('license_headers_under_test',
                                                  os.path.join(ROOT, 'tools', 'add_license_headers.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class OwnLibsTest(FmaosTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name

    def write(self, rel, body, header=HEADER):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(header + body)

    def third_party(self, rel):
        unit = core.parse(os.path.join(self.root, rel), rel, core.area_of(rel))
        return sorted(v.detail for v in core.check_units([unit], run.ALL_RULES) if v.rule.id == 'third_party_import')

    def test_own_library_by_short_name_is_allowed_foreign_is_not(self):
        self.write('modules/demo/lib/demolib/LIB.toml', 'name = "demolib"\nversion = "1.0"\n')
        self.write('modules/demo/lib/demolib/__init__.py', 'X = 1\n')
        self.write('modules/demo/lib/stranger/__init__.py', 'X = 1\n')          # без паспорта — не своя
        self.write('modules/demo/.safe_shell/cmd.py', 'import demolib\nimport stranger\nimport numpy\n')
        self.assertEqual(own_libs.own_library_names(self.root), frozenset({'demolib'}))
        self.assertEqual(self.third_party('modules/demo/.safe_shell/cmd.py'), ['numpy', 'stranger'])

    def test_example_marker_only_applies_in_the_role_or_skill_header(self):
        for folder, marked, example in (('.skills/demo/scripts', True, True), ('.roles', True, True),
                                        ('tools', True, False), ('.skills/demo/scripts', False, False)):
            rel = f'modules/demo/{folder}/example.py'
            marker = '# example code\n'
            body = 'import bpy\nimport logging\nprint("report")\n'
            self.write(rel, marker + body if marked else body + marker)
            unit = core.parse(os.path.join(self.root, rel), rel, core.area_of(rel))
            found = {(v.rule.id, v.detail) for v in core.check_units([unit], run.ALL_RULES)}
            self.assertEqual(('third_party_import', 'bpy') in found, not example)
            self.assertEqual(('print_or_logging', 'print()') in found, not example)
            self.assertIn(('print_or_logging', 'import logging'), found)

    def test_worker_module_is_known_only_in_service_folders(self):
        """`provider_settings` рождает строка запуска воркера (v26.113): в служебной подпапке модуля — свой, в коде
        процесса системы — сторонний (там его нет)."""
        self.write('modules/demo/.safe_shell/cmd.py', 'import provider_settings\n')
        self.write('modules/demo/state.py', 'import provider_settings\n')
        self.assertEqual(self.third_party('modules/demo/.safe_shell/cmd.py'), [])
        self.assertEqual(self.third_party('modules/demo/state.py'), ['provider_settings'])

    def test_nothing_foreign_is_allowed_yet(self):
        self.assertEqual(own_libs.ALLOWED_FOREIGN, {})

    def test_header_tool_walks_service_folders_and_own_libs_only(self):
        tool = header_tool()
        self.assertTrue(tool._walk_into(os.path.join(tool.ROOT, 'modules', 'images'), '.safe_shell'))
        self.assertTrue(tool._walk_into(os.path.join(tool.ROOT, 'modules', 'images', 'lib'), 'microimg'))
        self.assertFalse(tool._walk_into(tool.ROOT, '.hidden'))

    def test_role_header_stays_inside_the_yaml_header(self):
        tool = header_tool()
        conf = ('Dmitry Moskvin (VBDUnit)', '2026', 'Apache-2.0', 'CC-BY-4.0')
        text, action = tool.process('---\nname: demo.role\n---\n# Role\nProse.\n', tool.ROLE, conf)
        self.assertEqual(action, 'added')
        self.assertEqual(text.splitlines()[:3], ['---', '# SPDX-License-Identifier: CC-BY-4.0',
                                                 '# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)'])
        self.assertTrue(text.endswith('---\n# Role\nProse.\n'))
