# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сетевые транспорты модуля `mcp_tools` — обёртка: сценарии `scenario_http.py` идут в отдельном интерпретаторе
(им нужен модуль `net`, а копия его пакета в процессе тестов одна — её занял стенд `net`)."""
import unittest

from tests._support import world
from tests.base import ROOT

SCENARIO = 'tests.stand.mcp_tools.scenario_http'
#: Сценарии — секунды; запас на нагруженную машину CI.
DEADLINE = 300


class HttpTransportsStandTest(unittest.TestCase):
    def test_http_scenarios_pass_in_their_own_interpreter(self):
        completed = world.run_process([world.PYTHON, '-m', 'unittest', '-v', SCENARIO], cwd=ROOT,
                                      capture_output=True, text=True, timeout=DEADLINE)
        tail = '\n'.join(completed.stderr.splitlines()[-40:])
        self.assertEqual(completed.returncode, 0, f'сценарии сетевых транспортов MCP упали:\n{tail}')
        self.assertIn('OK', completed.stderr)
