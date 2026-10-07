# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Небезопасные модули в линтере (ТЗ 1.13 §1 п.10): папка `unsafe_*`/`*_unsafe` освобождается от правил внешней
среды только при флаге `--allow-unsafe-modules` (или ключе `modules_allow_unsafe` в `global_settings.toml` корня);
остальные правила системы на ней действуют всегда. Проверяется на временном дереве репозитория."""
import os
import tempfile

from tests.base import FmaosTestCase
from tools.lint import core, run

HEADER = '# SPDX-License-Identifier: Apache-2.0\n# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)\n'
BODY = 'import subprocess\nimport json\n\n\ndef init(ctx):\n    with open("x") as f:\n        return subprocess, json.loads(f.read())\n'


class UnsafeModulesLintTest(FmaosTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name
        for rel in ('modules/unsafe_echo/main.py', 'modules/echo_unsafe/main.py', 'modules/plain/main.py'):
            path = os.path.join(self.root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(HEADER + BODY)
        self.addCleanup(core.allow_unsafe_modules, False)

    def _rules(self, rel):
        unit = core.parse(os.path.join(self.root, rel), rel, core.area_of(rel))
        return sorted({v.rule.id for v in core.check_units([unit], run.ALL_RULES)})

    def test_without_the_flag_everything_is_checked(self):
        core.allow_unsafe_modules(False)
        self.assertIn('outside_world_outside_acts', self._rules('modules/unsafe_echo/main.py'))
        self.assertIn('outside_world_outside_acts', self._rules('modules/plain/main.py'))

    def test_with_the_flag_only_the_world_rules_are_silent(self):
        core.allow_unsafe_modules(True)
        for rel in ('modules/unsafe_echo/main.py', 'modules/echo_unsafe/main.py'):
            rules = self._rules(rel)
            self.assertNotIn('outside_world_outside_acts', rules, rel)
            self.assertIn('json_outside_protocol', rules, 'остальные правила системы действуют')
        self.assertIn('outside_world_outside_acts', self._rules('modules/plain/main.py'), 'сосед проверяется')

    def test_flag_is_read_from_global_settings(self):
        with open(os.path.join(self.root, 'global_settings.toml'), 'w', encoding='utf-8') as f:
            f.write('modules_allow_unsafe = true\n')
        self.assertTrue(core.read_unsafe_setting(self.root))
        self.assertFalse(core.read_unsafe_setting(os.path.join(self.root, 'modules')))

    def test_runner_accepts_the_flag(self):
        self.assertIn('--allow-unsafe-modules', run.USAGE)
