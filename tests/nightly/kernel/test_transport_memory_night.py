# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ночной замер пиков памяти транспорта на больших единицах (вердикт архитектора к находке гейта 1.16): приём большой
единицы держит не больше трёх тел разом, отправка с одновременным приёмом зеркала — не больше четырёх (ТЗ 1.11б §4.10).

Ход тот же, что у хаос-теста «большие единицы в обе стороны без взаимной блокировки пайпов», но с `tracemalloc`: он
считает каждое выделение памяти, и на свободно-поточной сборке замер идёт около двух минут против секунд без него
(замер гейта 1.16: 112 с против 3,5 с) — под общим потолком теста дневных слоёв он не помещается.

Класс наследует хаос-тест ради его опоры, а прогоняется только свой ночной тест (`load_tests`)."""
import unittest

from tests.chaos.transport import test_transport_chaos as chaos

#: Запас на служебные выделения сверх тел: один размер большой единицы.
SLACK = chaos.BIG


class TransportMemoryNightTest(chaos.TransportChaosTest):
    async def test_peaks_of_big_units_both_ways_stay_within_the_bodies(self):
        peak_receive, peak_send = await self.big_units_both_ways(measure=True)
        self.assertLess(peak_receive, 3 * chaos.BIG + SLACK, 'пик приёма: склейка, граница актов, чанк — не больше трёх тел')
        self.assertLess(peak_send, 4 * chaos.BIG + SLACK,
                        'пик отправки с одновременным приёмом зеркала — не больше четырёх тел')


def load_tests(loader, _tests, _pattern):
    """Только ночной замер: хаос-тесты класса-опоры здесь не повторяются."""
    return unittest.TestSuite([TransportMemoryNightTest('test_peaks_of_big_units_both_ways_stay_within_the_bodies')])
