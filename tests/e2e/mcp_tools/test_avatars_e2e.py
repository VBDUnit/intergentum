# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Аватары MCP в механике вызова по правам роли — обёртка: сценарий `scenario_avatars.py` идёт в отдельном
интерпретаторе (копии пакетов модулей в процессе тестов одни, быстрые стенды их уже заняли своими копиями).
Медленный слой (`python -m tests --slow`)."""
import unittest

from tests._support import world
from tests.base import ROOT

SCENARIO = 'tests.e2e.mcp_tools.scenario_avatars'
DEADLINE = 300


class McpAvatarsE2ETest(unittest.TestCase):
    def test_avatars_pass_in_their_own_interpreter(self):
        completed = world.run_process([world.PYTHON, '-m', 'unittest', '-v', SCENARIO], cwd=ROOT,
                                      capture_output=True, text=True, timeout=DEADLINE)
        tail = '\n'.join(completed.stderr.splitlines()[-40:])
        self.assertEqual(completed.returncode, 0, f'аватары MCP по правам роли упали:\n{tail}')
        self.assertIn('OK', completed.stderr)
