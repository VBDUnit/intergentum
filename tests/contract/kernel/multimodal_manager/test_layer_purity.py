# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §4 п.11: чистота слоёв по AST — в менеджере нет форматов и имён модулей; сторона без ядра (сеансы) не
импортирует сборку ядра и менеджеры; пул воркеров не знает эффекторов; менеджер не импортирует движок правил."""
import ast
import os

from tests.base import FmaosTestCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
MULTIMODAL = os.path.join(ROOT, 'kernel', 'multimodal')
KERNELLESS = ('session.py', 'schema.py', 'errors.py')
KERNEL_HEAVY = ('kernel.kernel', 'kernel.acts', 'kernel.activities', 'kernel.events', 'kernel.tools', 'kernel.globals',
                'kernel.rules', 'kernel.workers.worker', 'kernel.workers.pool', 'kernel.multimodal.manager',
                'kernel.multimodal.execution')
FORMAT_WORDS = ('image/', 'audio/', 'video/', "'png'", "'jpeg'", 'modules.')


def _imports(path):
    with open(path, 'rb') as f:
        tree = ast.parse(f.read())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and not node.level:
            yield node.module or ''


class MultimodalLayerPurityTest(FmaosTestCase):
    def test_no_formats_or_module_names_in_the_manager(self):
        for name in os.listdir(MULTIMODAL):
            if name.endswith('.py'):
                with open(os.path.join(MULTIMODAL, name), encoding='utf-8') as f:
                    text = f.read()
                for word in FORMAT_WORDS:
                    self.assertNotIn(word, text, f'{name}: менеджер не знает форматов и модулей ({word})')

    def test_session_side_does_not_raise_the_kernel(self):
        for name in KERNELLESS:
            for imported in _imports(os.path.join(MULTIMODAL, name)):
                self.assertFalse(imported.startswith(KERNEL_HEAVY), f'{name}: import {imported}')

    def test_manager_does_not_import_the_rules_engine(self):
        for name in os.listdir(MULTIMODAL):
            if name.endswith('.py'):
                for imported in _imports(os.path.join(MULTIMODAL, name)):
                    self.assertFalse(imported.startswith('kernel.rules'), f'{name}: движок правил зовёт менеджер, '
                                                                          f'не наоборот ({imported})')

    def test_pool_knows_nothing_about_effectors(self):
        folder = os.path.join(ROOT, 'kernel', 'workers')
        for name in os.listdir(folder):
            if name.endswith('.py'):
                for imported in _imports(os.path.join(folder, name)):
                    self.assertFalse(imported.startswith('kernel.multimodal'), f'{name}: {imported}')
