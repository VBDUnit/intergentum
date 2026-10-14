# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §2.8, §3 1.15б п.12: golden-кадры совпадают байт-в-байт и разбираются стороной без ядра; реестр видов записей
совпадает с кодом; формат — спецификация, не инструкция."""
import os

from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.record import Record
from kernel.serialization.structural import LABEL_BODY, DetachedUnpackContext
from kernel.snapshots import records as frame_records
from tests._support import world
from tests.base import ROOT, FmaosTestCase
from tests.golden.snapshots import builders
from tools.registries import snapshot_records

GOLDEN_DIR = os.path.join(ROOT, 'tests', 'golden', 'snapshots')


def golden_cases():
    return world.read_toml(os.path.join(GOLDEN_DIR, 'cases.toml'))['case']


class SnapshotGoldenTest(FmaosTestCase):
    def test_every_case_matches_byte_for_byte_and_reads_back_without_a_kernel(self):
        cases = golden_cases()
        self.assertGreaterEqual(len(cases), 5)
        for case in cases:
            with self.subTest(case=case['name']):
                expected = world.read_bytes(os.path.join(GOLDEN_DIR, f'case_{case["name"]}.bin'))
                records = builders.build(case['name'])
                produced = kernel_serialize_non_atomic(records)
                self.assertEqual(produced, expected, f'байты случая {case["name"]} разошлись с эталоном')
                self.assertEqual(kernel_serialize_non_atomic(builders.build(case['name'])), produced, 'детерминизм')
                values, offset = kernel_deserialize_non_atomic(expected)
                self.assertEqual(offset, len(expected))
                self.assertEqual(values, tuple(records))
                context = DetachedUnpackContext()
                for value in values:
                    if isinstance(value, Record) and value.label == LABEL_BODY:
                        context.feed_body_non_atomic(value)
                    else:
                        context.unpack_value_non_atomic(value)
                if records:
                    header = frame_records.parse_header(values[0])
                    self.assertEqual(header.kind, case['kind'])

    def test_files_and_table_agree(self):
        names = {case['name'] for case in golden_cases()}
        files = {name[5:-4] for name in world.listdir(GOLDEN_DIR) if name.startswith('case_') and name.endswith('.bin')}
        self.assertEqual(names, files)
        self.assertEqual(names, set(builders.CASES))

    def test_registry_of_frame_records_matches_the_code(self):
        # Режим сравнения генератора (ТЗ 1.15ж, пакет 5.5; T-02.7): реестр на диске сверяется с тем, что код породил бы
        # сейчас, без записи на диск. Раннер перегенерирует реестры до discovery, поэтому в полном прогоне эта сверка
        # проверяет работу генератора; устаревший файл виден при одиночном запуске и в разности рабочего дерева после
        # раннера.
        self.assertTrue(snapshot_records.check(ROOT), 'реестр отстал от кода: python tools/update_registries.py')
        text = snapshot_records.render_current(ROOT)
        for name, label in frame_records.labels().items():
            self.assertIn(f'`{name}`', text, f'метка {name} не описана в реестре')
            self.assertIn(f'0x{label:04X}', text)
        self.assertEqual(len(set(frame_records.labels().values())), len(frame_records.labels()), 'метки уникальны')
        self.assertTrue(all(0x0100 <= label <= 0x02FF for label in frame_records.labels().values()))

    def test_every_frame_label_constant_is_in_the_table_the_registry_is_made_of(self):
        """Независимый источник правды — константы `LABEL_*` модуля записей: запись, заведённая константой, но не
        внесённая в таблицу `RECORDS`, в реестр не попадёт, и сверка реестра с самой таблицей этого не увидит."""
        constants = {name.removeprefix('LABEL_'): value for name, value in vars(frame_records).items()
                     if name.startswith('LABEL_') and type(value) is int and 0x0100 < value <= 0x02FF}
        self.assertEqual(constants, frame_records.labels())
