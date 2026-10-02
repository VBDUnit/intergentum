# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11б §4.12: golden-набор транспорта (`tests/golden/transport_075/`) сходится с реализацией байт-в-байт для
обоих протоколов; эталоны — данные канона."""
import importlib

from tests.base import FmaosTestCase


class TransportGoldenTest(FmaosTestCase):
    def test_golden_check_passes(self):
        golden = importlib.import_module('tools.golden_075')
        self.assertEqual(golden.main(['--check']), 0)
        self.assertGreaterEqual(len(golden.TEXT_CASES), 6)
        self.assertGreaterEqual(len(golden.NATIVE_CASES), 3)
