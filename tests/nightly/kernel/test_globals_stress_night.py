# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ночной прогон стресса глобальных переменных (вердикт архитектора к отчёту 1.15ж, вопрос 14): в медленном слое
стресс облегчён под общий потолок теста 120 с (150 раундов); здесь — сверхполный объём: 905 раундов на поток против
прежних 400, которые шли 120,7 с без нагрузки и обрывали сторожем медленный и ночной прогон (найдено ночью 1.15з).
Потолок раундов — запас до срока ожидания потоков в ребёнке (десять дедлайнов ребёнка, 600 с).

Класс наследует стресс ради его опоры, а прогоняется только свой ночной тест (`load_tests`)."""
import unittest

from tests.soak.kernel import test_globals_stress as soak

NIGHT_ROUNDS = 905
#: Дедлайн результата ребёнка ночью: нагрузка — десятки минут, но конечна.
NIGHT_DEADLINE = 3600.0


class GlobalsStressNightTest(soak.GlobalsStressTest):
    def test_night_many_processes_and_threads_with_a_kill_in_the_middle(self):
        self.stress(NIGHT_ROUNDS, NIGHT_DEADLINE)


def load_tests(loader, _tests, _pattern):
    """Только ночной тест: унаследованный прогон медленного слоя здесь не повторяется."""
    return unittest.TestSuite([GlobalsStressNightTest('test_night_many_processes_and_threads_with_a_kill_in_the_middle')])
