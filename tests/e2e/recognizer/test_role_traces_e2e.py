# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эталонные трассы концепта 110 с модулем ролей — обёртка: сценарии `scenario_role_traces.py` идут в отдельном
интерпретаторе (копии пакетов модулей в процессе тестов одни, быстрые стенды их уже заняли своими копиями).
Медленный слой (`python -m tests --slow`)."""
import unittest

from tests._support import world
from tests.base import ROOT

SCENARIO = 'tests.e2e.recognizer.scenario_role_traces'
DEADLINE = 300


class RoleTraces110E2ETest(unittest.TestCase):
    def test_traces_pass_in_their_own_interpreter(self):
        completed = world.run_process([world.PYTHON, '-m', 'unittest', '-v', SCENARIO], cwd=ROOT,
                                      capture_output=True, text=True, timeout=DEADLINE)
        tail = '\n'.join(completed.stderr.splitlines()[-40:])
        self.assertEqual(completed.returncode, 0, f'трассы 110 с ролями упали:\n{tail}')
        self.assertIn('OK', completed.stderr)
