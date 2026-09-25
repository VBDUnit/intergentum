# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.7а §3.6–3.8: golden-набор канона байт-в-байт (детерминизм); fuzz 10 000 случайных структур замкнутого набора
— round-trip равен исходному; `kernel/serialization/` не импортирует модули и не использует pickle/json/base64."""
import ast
import datetime
import decimal
import fractions
import os
import random
import tomllib

from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from tests.base import ROOT
from tests.contract.kernel.serialization_078._support import UTC, SerializationContractCase, same

GOLDEN_DIR = os.path.join(ROOT, 'tests', 'golden', 'serialization_078')
#: Пространство имён выражений golden-случаев: только конструкторы замкнутого набора типов.
GOLDEN_NAMESPACE = {'Decimal': decimal.Decimal, 'Fraction': fractions.Fraction, 'datetime': datetime.datetime,
                    'timedelta': datetime.timedelta, 'timezone': datetime.timezone, 'UTC': UTC, 'inf': float('inf'),
                    'nan': float('nan'), 'frozenset': frozenset, 'set': set, 'bytes': bytes, 'range': range}


def golden_cases():
    with open(os.path.join(GOLDEN_DIR, 'cases.toml'), 'rb') as f:
        table = tomllib.load(f)
    return table['case']


def evaluate(expr):
    """Выражение случая → значения блока (кортеж); имена — только из `GOLDEN_NAMESPACE`."""
    return eval(expr, {'__builtins__': {}}, GOLDEN_NAMESPACE)


class GoldenTest(SerializationContractCase):
    def test_every_golden_case_matches_byte_for_byte_and_reads_back(self):
        cases = golden_cases()
        self.assertGreaterEqual(len(cases), 30, 'набор канона наполнен этим заходом')
        for case in cases:
            with self.subTest(case=case['name']):
                path = os.path.join(GOLDEN_DIR, f'case_{case["name"]}.bin')
                with open(path, 'rb') as f:
                    expected = f.read()
                values = evaluate(case['values'])
                options = {key: case[key] for key in ('compress',) if key in case}
                produced = kernel_serialize_non_atomic(values, **options)
                self.assertEqual(produced, expected, f'байты случая {case["name"]} разошлись с эталоном')
                back, offset = kernel_deserialize_non_atomic(expected)
                self.assertEqual(offset, len(expected))
                self.assertTrue(same(tuple(values), back), f'{case["name"]}: {values!r} → {back!r}')

    def test_golden_files_and_table_agree(self):
        names = {case['name'] for case in golden_cases()}
        files = {name[5:-4] for name in os.listdir(GOLDEN_DIR) if name.startswith('case_') and name.endswith('.bin')}
        self.assertEqual(names, files, 'каждому случаю — файл, каждому файлу — случай')


class FuzzTest(SerializationContractCase):
    #: Случайных структур в fuzz — 10 000 (ТЗ §3.7); при ~0,1 мс на структуру — единицы секунд.
    ROUNDS = 10_000

    def _value(self, rng, depth):
        kind = rng.randrange(14 if depth < 4 else 10)
        if kind == 0:
            return None
        if kind == 1:
            return rng.random() < 0.5
        if kind == 2:
            return rng.choice((rng.randrange(-300, 300), rng.randrange(-2 ** 70, 2 ** 70), 2 ** 63, -2 ** 63, 2 ** 64 - 1))
        if kind == 3:
            return rng.choice((rng.uniform(-1e9, 1e9), 0.0, -0.0, float('inf'), 1e-300))
        if kind == 4:
            return ''.join(rng.choice('abcяю日🎉 _') for _ in range(rng.randrange(0, 12)))
        if kind == 5:
            return bytes(rng.randrange(256) for _ in range(rng.randrange(0, 20)))
        if kind == 6:
            return decimal.Decimal(rng.choice(('0', '-1.50', '1E+5', '12345678901234567890.123')))
        if kind == 7:
            return fractions.Fraction(rng.randrange(-10 ** 12, 10 ** 12), rng.randrange(1, 10 ** 6))
        if kind == 8:
            base = datetime.datetime(2000, 1, 1, tzinfo=UTC if rng.random() < 0.5 else None)
            return base + datetime.timedelta(seconds=rng.randrange(0, 10 ** 9), microseconds=rng.randrange(10 ** 6))
        if kind == 9:
            return datetime.timedelta(seconds=rng.randrange(-10 ** 9, 10 ** 9), microseconds=rng.randrange(10 ** 6))
        size = rng.randrange(0, 4)
        if kind == 10:
            return [self._value(rng, depth + 1) for _ in range(size)]
        if kind == 11:
            return tuple(self._value(rng, depth + 1) for _ in range(size))
        if kind == 12:
            return {rng.randrange(100) for _ in range(size)}
        return {self._key(rng): self._value(rng, depth + 1) for _ in range(size)}

    def _key(self, rng):
        return rng.choice((rng.randrange(50), 'k' + str(rng.randrange(20)), True, (1, 'x'), rng.random() < 0.5))

    def test_random_structures_round_trip(self):
        rng = random.Random(0x0509_1992)
        for round_no in range(self.ROUNDS):
            values = tuple(self._value(rng, 0) for _ in range(rng.randrange(0, 3)))
            block = kernel_serialize_non_atomic(values, compress=rng.random() < 0.05)
            back, offset = kernel_deserialize_non_atomic(block)
            self.assertEqual(offset, len(block))
            self.assertTrue(same(values, back), f'раунд {round_no}: {values!r} → {back!r}')


class IsolationTest(SerializationContractCase):
    def test_serialization_package_imports_nothing_from_modules_and_no_foreign_codecs(self):
        package = os.path.join(ROOT, 'kernel', 'serialization')
        forbidden = {'pickle', 'json', 'base64', 'marshal', 'shelve', 'modules'}
        for name in sorted(os.listdir(package)):
            if not name.endswith('.py'):
                continue
            with open(os.path.join(package, name), encoding='utf-8') as f:
                tree = ast.parse(f.read(), filename=name)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    roots = {alias.name.split('.')[0] for alias in node.names}
                elif isinstance(node, ast.ImportFrom):
                    roots = {(node.module or '').split('.')[0]}
                else:
                    continue
                self.assertFalse(roots & forbidden, f'{name}: импорт {roots & forbidden}')
