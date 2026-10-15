# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ночной прогон стресса тиков (вердикт архитектора к отчёту 1.15з, вопрос 5): в медленном слое стадо облегчено до
300 потоков под общий потолок теста 120 с; здесь — полные 1000 потоков × 1000 тиков `notify_change()` по ТЗ 1.2
(замер 1.15з: ~240 с без нагрузки). Срок — с запасом на загруженную ночью машину, ночной потолок раннера — часы.

Класс наследует стресс ради его опоры, а прогоняется только свой ночной тест (`load_tests`)."""
import unittest

from tests.soak.kernel import test_identifiers_stress as soak

NIGHT_THREADS, NIGHT_TICKS = 1000, 1000
#: Срок стада ночью: вчетверо больше замера 1.15з на машине без нагрузки (~240 с) и с хвостом.
NIGHT_DEADLINE = 1992.0


class TickStressNightTest(soak.TickStressTest):
    def test_night_thousand_threads_times_thousand_ticks(self):
        self.ticks(NIGHT_THREADS, NIGHT_TICKS, NIGHT_DEADLINE)


def load_tests(loader, _tests, _pattern):
    """Только ночной тест: облегчённый прогон медленного слоя здесь не повторяется."""
    return unittest.TestSuite([TickStressNightTest('test_night_thousand_threads_times_thousand_ticks')])
