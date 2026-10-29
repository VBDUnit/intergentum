# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверка файлов `.compress` всех модулей репозитория (поручение архитектора 29.10: кривое дополнение бьёт по голове
при каждом прогоне тестов, а не живёт молча — модуль сжатия его просто пропускает с WARNING `compress.addition_invalid`,
и тип модуля перестаёт жаться).

Набор стенда — копии модуля сжатия и каждого модуля репозитория, у которого есть папка `.compress` (новый модуль
попадает под проверку сам). Каждый файл разбирается тем же кодом, что у сжатия (`catalog.decode` + `policy.
parse_addition`), на настоящем ядре с загруженными модулями: эффекторы действий, анализаторы целей и триплетов и
утверждения деревьев сверяются с реестрами. Файл не того расширения сжатие пропускает молча — здесь это ошибка.

Чинит файл сессия модуля-владельца: как писать — навык `modules`, `compress_additions.md`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

MODULE = 'compress'
FOLDER = '.compress'
SUFFIXES = ('.yaml', '.yml', '.toml')
MODULES_DIR = os.path.join(ROOT, 'modules')
_SET = []


def owners():
    """Модули репозитория с папкой `.compress`, по имени."""
    return sorted(name for name in os.listdir(MODULES_DIR)
                  if os.path.isdir(os.path.join(MODULES_DIR, name, FOLDER)) and name != MODULE)


def files_set():
    """Набор: копии сжатия и модулей-владельцев дополнений — один на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-compress-addition-files-')
        atexit.register(shutil.rmtree, folder, True)
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        for name in (MODULE,) + tuple(owners()):
            shutil.copytree(os.path.join(MODULES_DIR, name), os.path.join(folder, name), ignore=ignore)
        _SET.append(folder)
    return _SET[0]


def _assertions(tree):
    """Имена утверждений дерева: таблица `{ assert = …, … }` с вложенными деревьями либо голое имя."""
    if isinstance(tree, str):
        yield tree
    elif isinstance(tree, dict):
        if isinstance(tree.get('assert'), str):
            yield tree['assert']
        for value in tree.values():
            if isinstance(value, (dict, list)):
                yield from _assertions(value)
    elif isinstance(tree, list):
        for item in tree:
            yield from _assertions(item)


class AdditionFilesTest(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel(block_header_size=4096)
        load_modules(self.kernel, files_set(), {name: {'critical': True} for name in (MODULE,) + tuple(owners())})
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)

    def _names(self, addition):
        """Ссылки дополнения: (что, имя) — эффекторы, анализаторы, утверждения."""
        for target in addition.targets:
            if target.analyzer:
                yield 'анализатор', target.analyzer
        for _phase, action in addition.contributions:
            if action.effector:
                yield 'эффектор', action.effector
            for triplet in action.batch_limits:
                if triplet.analyzer:
                    yield 'анализатор', triplet.analyzer

    def problems(self, module):
        catalog = importlib.import_module(f'modules.{MODULE}.catalog')
        policy = importlib.import_module(f'modules.{MODULE}.policy')
        ctx = importlib.import_module(f'modules.{MODULE}.state').CTX
        folder = os.path.join(MODULES_DIR, module, FOLDER)
        found = []
        for name in sorted(os.listdir(folder)):
            where = f'modules/{module}/{FOLDER}/{name}'
            path = os.path.join(folder, name)
            if not os.path.isfile(path) or not name.endswith(SUFFIXES):
                found.append(f'{where}: не файл {"/".join(SUFFIXES)} — сжатие его пропустит молча')
                continue
            with open(path, 'rb') as stream:
                data = stream.read()
            try:
                raw = catalog.decode(ctx, path, data)
                addition = policy.parse_addition(raw)
            except ValueError as error:
                found.append(f'{where}: {error}')
                continue
            multimodal = self.kernel.multimodal
            for kind, effector in self._names(addition):
                if not multimodal.kernel_effector_exists_atomic(effector):
                    found.append(f'{where}: {kind} «{effector}» не зарегистрирован')
            trees = [item.get('action', {}).get(key) for item in raw.get('contributions', [])
                     for key in ('chunk_assertion', 'batch_limits')]
            trees += [target.get('chunk_assertion') for target in raw.get('targets', [])]
            for assertion in sorted(set(_assertions(trees))):
                if not self.kernel.rules.kernel_assertion_exists_atomic(assertion):
                    found.append(f'{where}: утверждение «{assertion}» не зарегистрировано')
        return found

    async def test_every_compress_addition_parses_and_names_registered_entities(self):
        self.assertTrue(owners(), 'в репозитории нет ни одной папки .compress — проверять нечего?')
        for module in owners():
            with self.subTest(module=module):
                problems = self.problems(module)
                self.assertEqual(problems, [], '\n'.join(problems))
