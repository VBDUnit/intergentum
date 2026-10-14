# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11б §4.11: чистота слоя — внешний мир только в телах актов и в `DescriptorChannel`; `splitlines` нигде;
`json` в транспорте нет, `base64` — только в текстовом протоколе ради data-URI."""
import ast
import os

from tests._support import world
from tests.base import FmaosTestCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(world.abspath(__file__))))))
TRANSPORT = os.path.join(ROOT, 'kernel', 'transport')
STDIO_ACTS = os.path.join(ROOT, 'kernel', 'acts', 'builtin', 'stdio', '__init__.py')
PROC_ACTS = os.path.join(ROOT, 'kernel', 'acts', 'builtin', 'proc', '__init__.py')
OUTSIDE_WORLD_MODULES = ('subprocess', 'select', 'socket')
OUTSIDE_WORLD_CALLS = ('open',)
OS_IO_ATTRS = ('read', 'write', 'pipe', 'dup', 'dup2', 'close', 'fdopen')
#: Листы без импортов системы, которые телам актов звать можно поимённо (ТЗ 1.15ж, пакет 4.11; вердикт 3.3).
ACT_BODY_LEAVES = ('kernel.transport.pipe_wait',)


def _parse(path):
    with world.open_file(path, 'rb') as f:
        return ast.parse(f.read()), f.name


def _imports(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            yield node.module or ''


class TransportPurityTest(FmaosTestCase):
    def _modules(self):
        return sorted(os.path.join(TRANSPORT, name) for name in world.listdir(TRANSPORT) if name.endswith('.py'))

    def test_no_outside_world_outside_descriptor_channel(self):
        for path in self._modules():
            tree, _ = _parse(path)
            is_channel = os.path.basename(path) in ('channel.py', 'pipe_wait.py')
            for name in _imports(tree):
                root = name.split('.')[0]
                if root in OUTSIDE_WORLD_MODULES and not is_channel:
                    self.fail(f'{path}: импорт {name} вне тел актов')
                self.assertNotEqual(root, 'json', f'{path}: JSON в транспорте запрещён')
                if root == 'base64':
                    self.assertEqual(os.path.basename(path), 'text_protocol.py', f'{path}: base64 только для data-URI')
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    func = node.func
                    if isinstance(func, ast.Name) and func.id in OUTSIDE_WORLD_CALLS:
                        self.fail(f'{path}: голый {func.id}()')
                    if (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == 'os'
                            and func.attr in OS_IO_ATTRS and not is_channel):
                        self.fail(f'{path}: os.{func.attr} вне DescriptorChannel')

    def test_no_splitlines_in_transport_and_stdio_acts(self):
        for path in self._modules() + [STDIO_ACTS, PROC_ACTS]:
            tree, _ = _parse(path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr == 'splitlines':
                    self.fail(f'{path}: str.splitlines() в транспорте запрещён (рвёт по \\v)')

    def test_act_bodies_import_only_from_acts(self):
        for path in (STDIO_ACTS, PROC_ACTS):
            tree, _ = _parse(path)
            for name in _imports(tree):
                if name.startswith('kernel.') and name not in ACT_BODY_LEAVES:
                    self.assertTrue(name.startswith('kernel.acts'), f'{path}: импорт {name} из тел актов')
