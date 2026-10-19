# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Межкомнатные близнецы базовых тулов на настоящих процессах — обёртка: сценарии `scenario_interroom.py` идут в
отдельном интерпретаторе (копия пакета `modules.basic_tools` в процессе тестов одна, быстрый стенд её уже занял).
Медленный слой (`python -m tests --slow`)."""
import unittest

from tests._support import world
from tests.base import ROOT

SCENARIO = 'tests.e2e.basic_tools.scenario_interroom'
#: Три сценария по процессу-ребёнку каждый, с запасом на слабую машину.
DEADLINE = 300


class InterroomE2ETest(unittest.TestCase):
    def test_scenarios_pass_in_their_own_interpreter(self):
        completed = world.run_process([world.PYTHON, '-m', 'unittest', '-v', SCENARIO], cwd=ROOT,
                                      capture_output=True, text=True, timeout=DEADLINE)
        tail = '\n'.join(completed.stderr.splitlines()[-40:])
        self.assertEqual(completed.returncode, 0, f'сценарии межкомнатных тулов на процессах упали:\n{tail}')
        self.assertIn('OK', completed.stderr)
