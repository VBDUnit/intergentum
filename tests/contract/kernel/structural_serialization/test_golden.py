# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11а §3.10: структурные записи совпадают с эталонами байт-в-байт и читаются обратно; одна и та же сущность
укладывается в одинаковые байты повторно. Случаи строятся без ядра (сущности стороны без ядра с фиксированными
идентификаторами) — см. `tests/golden/serialization_078/structural/builders.py`."""
import os
import tomllib

from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from tests.base import ROOT
from tests.contract.kernel.structural_serialization._support import StructuralContractCase
from tests.golden.serialization_078.structural import builders

GOLDEN_DIR = os.path.join(ROOT, 'tests', 'golden', 'serialization_078', 'structural')


def golden_cases():
    with open(os.path.join(GOLDEN_DIR, 'cases.toml'), 'rb') as f:
        return tomllib.load(f)['case']


class StructuralGoldenTest(StructuralContractCase):
    def test_every_case_matches_byte_for_byte_and_reads_back(self):
        cases = golden_cases()
        self.assertGreaterEqual(len(cases), 7, 'набор структурных эталонов наполнен этим заходом')
        for case in cases:
            with self.subTest(case=case['name']):
                with open(os.path.join(GOLDEN_DIR, f'case_{case["name"]}.bin'), 'rb') as f:
                    expected = f.read()
                records = builders.build(case['name'])
                produced = kernel_serialize_non_atomic(records)
                self.assertEqual(produced, expected, f'байты случая {case["name"]} разошлись с эталоном')
                self.assertEqual(kernel_serialize_non_atomic(builders.build(case['name'])), produced, 'детерминизм')
                back, offset = kernel_deserialize_non_atomic(expected)
                self.assertEqual(offset, len(expected))
                self.assertEqual(back, tuple(records))

    def test_files_and_table_agree(self):
        names = {case['name'] for case in golden_cases()}
        files = {name[5:-4] for name in os.listdir(GOLDEN_DIR) if name.startswith('case_') and name.endswith('.bin')}
        self.assertEqual(names, files)
        self.assertEqual(names, set(builders.CASES), 'каждому случаю таблицы — строитель')
