# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд прав на тулы стоковых ролей и прав окон GUI — обёртка: сценарии `scenario_*.py` идут в отдельном
интерпретаторе (стенд грузит все модули разом, а копия пакета модуля в процессе тестов одна — правило «один модуль —
одна папка на процесс»)."""
import unittest

from tests._support import world
from tests.base import ROOT

DEADLINE = 600


class RightsStandTest(unittest.TestCase):
    def test_rights_stand_passes_in_its_own_interpreter(self):
        completed = world.run_process([world.PYTHON, '-m', 'unittest', 'discover', '-s', 'tests/stand/rights',
                                       '-p', 'scenario_*.py', '-t', '.'], cwd=ROOT, capture_output=True, text=True,
                                      timeout=DEADLINE)
        tail = '\n'.join(completed.stderr.splitlines()[-80:])
        self.assertEqual(completed.returncode, 0, f'стенд прав упал:\n{tail}')
        self.assertIn('OK', completed.stderr)
