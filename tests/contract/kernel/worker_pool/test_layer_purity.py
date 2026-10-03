# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11в §4 п.7: чистота слоёв по AST — слой `sync/` о воркерах не знает; сторона воркера не импортирует ядро,
менеджеры и акты; импорт по строке — только в функции ленивого импорта исполнителя; в пакете нет чужих пулов,
чужих сериализаций и знания об эффекторах; сериализатор и транспорт пакет воркеров не импортируют."""
import ast
import os

from tests.base import FmaosTestCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))))
WORKERS = os.path.join(ROOT, 'kernel', 'workers')
FORBIDDEN_IN_WORKERS = ('multiprocessing', 'concurrent', 'subprocess', 'threading', 'json', 'pickle', 'marshal', 'base64')
KERNELLESS_FILES = ('executor.py', 'tasks.py', 'errors.py')
KERNEL_HEAVY = ('kernel.kernel', 'kernel.acts', 'kernel.blocks', 'kernel.activities', 'kernel.events', 'kernel.tools',
                'kernel.globals', 'kernel.workers.worker', 'kernel.workers.pool')
LAZY_IMPORT_FUNCTION = 'resolve_callable'


def _parse(path):
    with open(path, 'rb') as f:
        return ast.parse(f.read())


def _imports(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            yield node.module or ''


def _py_files(folder):
    for name in sorted(os.listdir(folder)):
        if name.endswith('.py'):
            yield name, os.path.join(folder, name)


class WorkerLayerPurityTest(FmaosTestCase):
    def test_sync_pool_knows_nothing_above_the_layer(self):
        tree = _parse(os.path.join(ROOT, 'sync', 'async_pool.py'))
        for name in _imports(tree):
            self.assertFalse(name.startswith(('kernel', 'modules')), name)

    def test_workers_package_has_no_foreign_pools_or_serializers(self):
        for name, path in _py_files(WORKERS):
            tree = _parse(path)
            for imported in _imports(tree):
                self.assertNotIn(imported.split('.')[0], FORBIDDEN_IN_WORKERS, f'{name}: import {imported}')
            with open(path, encoding='utf-8') as f:
                self.assertNotIn('эффектор', f.read().lower(), f'{name}: пул не знает об эффекторах')

    def test_worker_side_does_not_import_the_kernel(self):
        for name in KERNELLESS_FILES:
            tree = _parse(os.path.join(WORKERS, name))
            for imported in _imports(tree):
                self.assertFalse(imported.startswith(KERNEL_HEAVY), f'{name}: import {imported}')

    def test_import_by_string_only_in_the_lazy_import_function(self):
        for name, path in _py_files(WORKERS):
            tree = _parse(path)
            for function in ast.walk(tree):
                if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                uses = [n for n in ast.walk(function) if isinstance(n, ast.Attribute) and n.attr == 'import_module']
                if uses:
                    self.assertEqual((name, function.name), ('executor.py', LAZY_IMPORT_FUNCTION))
            top_level = [n for n in tree.body if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)
                         and isinstance(n.value.func, ast.Attribute) and n.value.func.attr == 'import_module']
            self.assertEqual(top_level, [], name)

    def test_serializer_and_transport_do_not_import_workers(self):
        for folder in (os.path.join(ROOT, 'kernel', 'serialization'), os.path.join(ROOT, 'kernel', 'transport')):
            for dirpath, _dirs, files in os.walk(folder):
                for name in files:
                    if name.endswith('.py'):
                        for imported in _imports(_parse(os.path.join(dirpath, name))):
                            self.assertFalse(imported.startswith('kernel.workers'), f'{name}: {imported}')
