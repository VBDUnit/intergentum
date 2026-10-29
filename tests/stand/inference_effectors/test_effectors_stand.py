# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля инференсных эффекторов — обёртка: сценарии `scenario_effectors.py` идут в отдельном интерпретаторе
(им нужен модуль инференса, а копия его пакета в процессе тестов одна — её занял стенд инференса)."""
import unittest

from tests._support import world
from tests.base import ROOT

SCENARIO = 'tests.stand.inference_effectors.scenario_effectors'
#: Сценарии — секунды; запас на нагруженную машину CI.
DEADLINE = 400


class EffectorsStandTest(unittest.TestCase):
    def test_effector_scenarios_pass_in_their_own_interpreter(self):
        completed = world.run_process([world.PYTHON, '-m', 'unittest', '-v', SCENARIO], cwd=ROOT,
                                      capture_output=True, text=True, timeout=DEADLINE)
        tail = '\n'.join(completed.stderr.splitlines()[-60:])
        self.assertEqual(completed.returncode, 0, f'сценарии эффекторов упали:\n{tail}')
        self.assertIn('OK', completed.stderr)
