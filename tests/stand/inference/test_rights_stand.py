# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Права → объявления тулов с настоящим распознавателем — обёртка: сценарии `scenario_rights.py` идут в отдельном
интерпретаторе (копия пакета распознавателя в процессе тестов одна, стенд распознавателя её уже занял)."""
import unittest

from tests._support import world
from tests.base import ROOT

SCENARIO = 'tests.stand.inference.scenario_rights'
DEADLINE = 300


class RightsStandTest(unittest.TestCase):
    def test_rights_scenarios_pass_in_their_own_interpreter(self):
        completed = world.run_process([world.PYTHON, '-m', 'unittest', '-v', SCENARIO], cwd=ROOT,
                                      capture_output=True, text=True, timeout=DEADLINE)
        tail = '\n'.join(completed.stderr.splitlines()[-60:])
        self.assertEqual(completed.returncode, 0, f'сценарии прав упали:\n{tail}')
        self.assertIn('OK', completed.stderr)
