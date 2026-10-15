# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ночной soak слоя синхронизации (вердикт архитектора к отчёту 1.15з, вопрос 6): в медленном слое soak облегчён до
90 с под общий потолок теста 120 с; здесь — десять минут ровной нагрузки по ТЗ 1.1 (замер 1.15з: 608 с, зелёный).

Класс наследует soak ради его опоры, а прогоняется только свой ночной тест (`load_tests`)."""
import unittest

from tests.soak.sync import test_stress as soak

#: Десять минут по ТЗ 1.1.
NIGHT_SOAK_SECONDS = 600.0


class SoakNightTest(soak.SoakTest):
    def test_night_ten_minutes_under_load_memory_and_threads_are_flat(self):
        self.soak(NIGHT_SOAK_SECONDS)


def load_tests(loader, _tests, _pattern):
    """Только ночной тест: облегчённый soak медленного слоя здесь не повторяется."""
    return unittest.TestSuite([SoakNightTest('test_night_ten_minutes_under_load_memory_and_threads_are_flat')])
