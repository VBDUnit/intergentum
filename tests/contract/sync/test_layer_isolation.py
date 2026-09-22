# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейт канона: слой ниже ядра — `sync/` не импортирует `kernel`/`modules` и ничего вне stdlib (навык §9, §12 п.7)."""
import ast
import os
import sys

from tests.base import ROOT, FmaosTestCase

#: Пакеты репозитория, которых слой не знает: всё, что выше него, и оснастка.
FORBIDDEN_ROOTS = frozenset(('kernel', 'modules', 'tools', 'tests'))


def _sync_files():
    for dirpath, dirnames, filenames in os.walk(os.path.join(ROOT, 'sync')):
        dirnames[:] = [d for d in dirnames if d != '__pycache__']
        for name in filenames:
            if name.endswith('.py'):
                yield os.path.join(dirpath, name)


def _import_roots(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name.split('.')[0]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            yield (node.module or '').split('.')[0]


class LayerIsolationTest(FmaosTestCase):
    def test_sync_has_files(self):
        """Слой существует: в `sync/` есть код, а не только шапка пакета."""
        self.assertGreater(len(list(_sync_files())), 1)

    def test_sync_imports_only_stdlib_and_itself(self):
        """Каждый импорт в `sync/` — stdlib или сам `sync`; ни `kernel`, ни `modules`, ни сторонних."""
        stdlib = set(sys.stdlib_module_names)
        offences = []
        for path in _sync_files():
            with open(path, 'rb') as handle:
                tree = ast.parse(handle.read(), filename=path)
            for root in _import_roots(tree):
                if root in FORBIDDEN_ROOTS or (root not in stdlib and root != 'sync'):
                    offences.append(f'{os.path.relpath(path, ROOT)}: import {root}')
        self.assertEqual(offences, [])

    def test_sync_does_not_mention_kernel_api(self):
        """Ни одного `kernel_*` имени в коде слоя: слой не знает ядра (навык §2, §9)."""
        offences = []
        for path in _sync_files():
            with open(path, 'rb') as handle:
                tree = ast.parse(handle.read(), filename=path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Name) and node.id.startswith('kernel_'):
                    offences.append(f'{os.path.relpath(path, ROOT)}:{node.lineno}: {node.id}')
                elif isinstance(node, ast.Attribute) and node.attr.startswith('kernel_'):
                    offences.append(f'{os.path.relpath(path, ROOT)}:{node.lineno}: .{node.attr}')
        self.assertEqual(offences, [])
