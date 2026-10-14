# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 4.6 (TRN-05, TRN-09): накопители декодеров линейны. Нативный: единицы из одной порции не
копируют остаток буфера каждая; текстовый: длинная строка из многих порций не пересматривается с начала на каждой.
Мера — процессорное время при учетверении входа: линейный рост даёт около ×4, квадратичный — около ×16; порог ×8
оставляет запас на шум и не пропускает квадрат. Лучшее из трёх замеров — против случайных пауз машины."""

from tests._support import world
from tests.contract.kernel.transport_075._support import TransportContractCase

#: Учетверение входа и порог отношения времён: между линейным ×4 и квадратичным ×16.
GROWTH = 4
RATIO_LIMIT = 8.0
REPEATS = 3


def _best_time(run):
    best = None
    for _ in range(REPEATS):
        started = world.process_time()
        run()
        spent = world.process_time() - started
        best = spent if best is None else min(best, spent)
    return max(best, 1e-6)


class AccumulatorGrowthTest(TransportContractCase):
    def test_native_units_from_one_portion_are_linear(self):
        protocol = self.native_protocol(detached=True)
        # Единица в полкилобайта: копия остатка на каждой единице заметна рядом со стоимостью её разбора.
        unit, _holds = protocol.encode_object({'метка': 1992, 'хвост': b'\x05' * 509})

        def decode(count):
            portion = unit * count
            def run():
                units = protocol.decoder().feed(portion)
                self.assertEqual(len(units), count)
            return run

        small = _best_time(decode(1000))
        large = _best_time(decode(1000 * GROWTH))
        self.assertLess(large / small, RATIO_LIMIT, f'рост ×{large / small:.1f} при входе ×{GROWTH}: квадратичность')

    def test_native_big_unit_across_many_portions_is_linear(self):
        protocol = self.native_protocol(detached=True)

        def decode(pieces):
            unit, _holds = protocol.encode_object(b'\x19' * (pieces * 905))
            step = len(unit) // pieces + 1
            parts = [unit[start:start + step] for start in range(0, len(unit), step)]
            def run():
                decoder = protocol.decoder()
                got = [u for part in parts for u in decoder.feed(part)]
                self.assertEqual(len(got), 1)
            return run

        small = _best_time(decode(1000))
        large = _best_time(decode(1000 * GROWTH))
        self.assertLess(large / small, RATIO_LIMIT, f'рост ×{large / small:.1f} при входе ×{GROWTH}: квадратичность')

    def test_text_long_line_across_many_portions_is_linear(self):
        protocol = self.text_protocol()

        def decode(pieces):
            part = b'a' * 1024
            def run():
                decoder = protocol.decoder()
                for _ in range(pieces):
                    self.assertEqual(decoder.feed(part), ())
                self.assertEqual(len(decoder.feed(b'\n')), 1)
            return run

        # 4 МиБ: миллисекунды меньшего замера тонули бы в шуме. Строка в мегабайты уже не помещается в кеш процессора:
        # склейка и декодирование 16 МиБ дороже на байт, чем 4 МиБ, и линейный рост ×4 выглядит как ×6–×10 — у порога
        # ×8. Поэтому рост входа здесь ×8 и порог — середина между линейным (×8) и квадратичным (×64) на логарифмической
        # шкале, ×8^1,5 ≈ 22,6 (ТЗ 1.15ж: найдено полным прогоном).
        growth = 2 * GROWTH
        small = _best_time(decode(4000))
        large = _best_time(decode(4000 * growth))
        self.assertLess(large / small, growth ** 1.5, f'рост ×{large / small:.1f} при входе ×{growth}: квадратичность')

    def test_text_many_lines_in_one_portion_are_linear(self):
        protocol = self.text_protocol()

        def decode(count):
            portion = b'line of text\r\n' * count
            def run():
                self.assertEqual(len(protocol.decoder().feed(portion)), count)
            return run

        small = _best_time(decode(2000))
        large = _best_time(decode(2000 * GROWTH))
        self.assertLess(large / small, RATIO_LIMIT, f'рост ×{large / small:.1f} при входе ×{GROWTH}: квадратичность')
