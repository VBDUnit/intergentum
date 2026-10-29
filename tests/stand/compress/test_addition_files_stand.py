# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверка файлов `.compress` всех модулей репозитория (поручение архитектора 29.10: кривое дополнение бьёт по голове
при каждом прогоне тестов, а не живёт молча — модуль сжатия его просто пропускает с WARNING `compress.addition_invalid`,
и тип модуля перестаёт жаться).

Набор стенда — копии модулей инференса и инференсных эффекторов (`converter_any_llm` дополнений — их), модуля сжатия и
каждого модуля репозитория, у которого есть папка `.compress` (новый модуль попадает под проверку сам). Каждый файл
разбирается тем же кодом, что у сжатия (`catalog.decode` + `policy.parse_addition`), на настоящем ядре с загруженными
модулями: эффекторы действий, анализаторы целей и триплетов, утверждения деревьев сверяются с реестрами. Файл не того
расширения сжатие пропускает молча — здесь это ошибка.

Чинит файл сессия модуля-владельца: как писать — навык `modules`, `compress_additions.md`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from tests._support.module_packages import load_modules
from tests._support.waiting import within
from tests.base import ROOT
from tests.stand.inference._support import InferenceStandCase, MODULE as INFERENCE, settings_text

COMPRESS = 'compress'
EFFECTORS = 'inference_effectors'
FOLDER = '.compress'
SUFFIXES = ('.yaml', '.yml', '.toml')
MODULES_DIR = os.path.join(ROOT, 'modules')
_SET = []


def owners():
    """Модули репозитория с папкой `.compress`, по имени."""
    return sorted(name for name in os.listdir(MODULES_DIR)
                  if os.path.isdir(os.path.join(MODULES_DIR, name, FOLDER)) and name != COMPRESS)


def modules():
    return tuple(dict.fromkeys((INFERENCE, EFFECTORS, COMPRESS) + tuple(owners())))


def files_set():
    """Набор: копии инференса, эффекторов, сжатия и модулей-владельцев дополнений — один на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-compress-addition-files-')
        atexit.register(shutil.rmtree, folder, True)
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        for name in modules():
            shutil.copytree(os.path.join(MODULES_DIR, name), os.path.join(folder, name), ignore=ignore)
        _SET.append(folder)
    return _SET[0]


def _assertions(tree):
    """Имена утверждений дерева: голое имя-строка в корне либо поле `assert` таблиц на любой глубине. Прочие строки —
    аргументы утверждений (`values = ["text/markdown", …]` у `str.value_in`), не имена."""
    if isinstance(tree, str):
        yield tree
    elif isinstance(tree, dict):
        yield from _in_table(tree)


def _in_table(table):
    if isinstance(table.get('assert'), str):
        yield table['assert']
    for value in table.values():
        if isinstance(value, dict):
            yield from _in_table(value)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    yield from _in_table(item)


class AdditionFilesTest(InferenceStandCase):
    def load_modules(self):
        self.addAsyncCleanup(self._shutdown_pool)
        load_modules(self.kernel, files_set(), {name: {'critical': True} for name in modules()})

    async def _shutdown_pool(self):
        await within(self.kernel.multimodal.shutdown_pool_async(emergency=True))

    @staticmethod
    def write_settings(script=(), **kwargs):
        with open(os.path.join(files_set(), INFERENCE, 'settings.toml'), 'w', encoding='utf-8') as stream:
            stream.write(settings_text(script, **kwargs))

    def check(self, where, path, data):
        """Беды одного файла дополнения: разбор кодом сжатия, затем имена против реестров."""
        catalog = importlib.import_module(f'modules.{COMPRESS}.catalog')
        policy = importlib.import_module(f'modules.{COMPRESS}.policy')
        ctx = importlib.import_module(f'modules.{COMPRESS}.state').CTX
        try:
            raw = catalog.decode(ctx, path, data)
            addition = policy.parse_addition(raw)
        except ValueError as error:                      # UnicodeDecodeError, TOMLDecodeError, YAML, PolicyError
            return [f'{where}: {error}']
        found = []
        names = [('анализатор', target.analyzer) for target in addition.targets if target.analyzer]
        for _phase, action in addition.contributions:
            if action.effector:
                names.append(('эффектор', action.effector))
            names.extend(('анализатор', triplet.analyzer) for triplet in action.batch_limits if triplet.analyzer)
        for kind, name in names:
            if not self.kernel.multimodal.kernel_effector_exists_atomic(name):
                found.append(f'{where}: {kind} «{name}» не зарегистрирован')
        trees = [target.get('chunk_assertion') for target in raw.get('targets', [])]
        for item in raw.get('contributions', []):
            action = item.get('action', {})
            trees.append(action.get('chunk_assertion'))
            trees.extend(triplet.get('overflow_assertion') for triplet in action.get('batch_limits', []))
        for tree in trees:
            for name in _assertions(tree):
                if not self.kernel.rules.kernel_assertion_exists_atomic(name):
                    found.append(f'{where}: утверждение «{name}» не зарегистрировано')
        return found

    def problems(self, module):
        folder = os.path.join(MODULES_DIR, module, FOLDER)
        found = []
        for name in sorted(os.listdir(folder)):
            where = f'modules/{module}/{FOLDER}/{name}'
            path = os.path.join(folder, name)
            if not os.path.isfile(path) or not name.endswith(SUFFIXES):
                found.append(f'{where}: не файл {"/".join(SUFFIXES)} — сжатие его пропустит молча')
                continue
            with open(path, 'rb') as stream:
                found.extend(self.check(where, path, stream.read()))
        return found

    async def test_every_compress_addition_parses_and_names_registered_entities(self):
        self.assertTrue(owners(), 'в репозитории есть модули с дополнением к политике сжатия')
        for module in owners():
            with self.subTest(module=module):
                found = self.problems(module)
                self.assertEqual(found, [], f'дополнение модуля «{module}» сжатие не примет — чинит сессия модуля '
                                            f'(навык modules, compress_additions.md):\n' + '\n'.join(found))

    async def test_a_broken_file_is_caught(self):
        """Проверка видит то, что должна: нет пределов пачки, неизвестные эффектор и утверждение; аргумент-список
        утверждения за имя не принимается."""
        head = '[[contributions]]\nphase = 1\n[contributions.action]\nkind = "REPLACE_EACH"\n'
        limit = ('[[contributions.action.batch_limits]]\nanalyzer = "analyzer_any_constant"\nparameters = { value = 1 }\n'
                 'aggregator = { kind = "SUM" }\noverflow_assertion = { assert = "num.greater_than", value = 5 }\n')
        good = ('effector = "processor_text_truncate"\nchunk_assertion = { assert = "chunk.hint_asserts", inner = '
                '{ assert = "str.value_in", values = ["text/markdown", "text/html"] } }\n')
        cases = {
            'пределы пачки': (head + good, 'batch_limits'),
            'эффектор': (head + good.replace('processor_text_truncate', 'processor_no_such') + limit,
                         'processor_no_such'),
            'утверждение': (head + good.replace('str.value_in', 'str.no_such') + limit, 'str.no_such'),
        }
        for case, (text, fragment) in cases.items():
            with self.subTest(case=case):
                found = self.check('probe', 'probe.toml', text.encode('utf-8'))
                self.assertTrue(found and all(fragment in line for line in found), found)
        self.assertEqual(self.check('probe', 'probe.toml', (head + good + limit).encode('utf-8')), [])
