# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Замеры детектора (ТЗ 2.3 §2.6б, §5 «Производительность») — только под `--slow`: детектор работает в синхронном
обработчике под замком ядра, и худший вход сообщения предельного размера обязан укладываться в доли секунды, а время —
расти линейно с числом участков и вызовов. Функциональные версии без порогов — `tests/stand/recognizer/test_fuzz_stand.py`
и `test_detector_stand.py` (`TakenSpansTest`).

Пороги — с пятикратным запасом над замером 21.10 на машине разработки (худшее — 0,4 с на 15000 вызовах в одном
сообщении); линейность — отношение времён при учетверении входа (линейно — около 4, квадратично — около 16)."""
import unittest

from tests._support import world
from tests.stand.recognizer.test_fuzz_stand import FuzzCase

SIZE = 199205
#: Потолок на один худший вход предельного размера, с.
CEILING = 2.0
#: Потолок отношения времён при учетверении входа: выше — рост сверхлинейный.
LINEAR_RATIO = 8.0


class DetectorTimingTest(FuzzCase):
    def timed(self, text):
        started = world.perf_counter()
        self.check(text)
        return world.perf_counter() - started

    def test_worst_inputs_of_the_size_limit_stay_under_the_ceiling(self):
        cases = {
            'маркер и скобки': '<tool_call>' + '[' * SIZE,
            'маркер и экраны': '<tool_call>{"a": "' + '"\\' * (SIZE // 2),
            'маркер и буквы': '<tool_call>' + 'a' * SIZE,
            'вложенность': '<tool_call>' + '{"a":' * (SIZE // 5),
            'пустые маркеры': '<tool_call>{}</tool_call>' * (SIZE // 25),
            'голые вызовы': 'read_file(x) ' * (SIZE // 13),
            'большой аргумент': '{"name": "read_file", "arguments": {"path": "' + 'x' * SIZE + '"}}',
            'пары GLM': '<tool_call>read_file' + '<arg_key>k</arg_key><arg_value>v</arg_value>' * (SIZE // 44),
            'строки Gemma': '<|tool_call>call:read_file{' + 'k:<|"|>v<|"|>,' * (SIZE // 14) + '}<tool_call|>',
            'рассуждения': '<think>' * (SIZE // 7),
        }
        for name, text in cases.items():
            self.assertLess(self.timed(text), CEILING, name)

    def test_time_grows_linearly_with_regions_and_calls(self):
        for unit in ('<tool_call>{}</tool_call>', 'read_file(x) ', '<tool_call>{"name": "read_file"}</tool_call>'):
            small = min(self.timed(unit * 1992) for _ in range(3))
            large = min(self.timed(unit * 1992 * 4) for _ in range(3))
            self.assertLess(large / small, LINEAR_RATIO, unit)


if __name__ == '__main__':
    unittest.main()
