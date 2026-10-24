# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля ролей — обёртка: сценарии `scenario_*.py` идут в отдельном интерпретаторе. Стенд грузит рядом с
ролями настоящий распознаватель и поддельный инференс, а копия пакета модуля в процессе тестов одна (правило «один
модуль — одна папка на процесс»): в общем процессе стенды распознавателя и инференса занимают те же имена своими
копиями — кто второй, тот не грузится."""
import unittest

from tests._support import world
from tests.base import ROOT

DEADLINE = 600


class RolesStandTest(unittest.TestCase):
    def test_roles_stand_passes_in_its_own_interpreter(self):
        completed = world.run_process([world.PYTHON, '-m', 'unittest', 'discover', '-s', 'tests/stand/roles',
                                       '-p', 'scenario_*.py', '-t', '.'], cwd=ROOT, capture_output=True, text=True,
                                      timeout=DEADLINE)
        tail = '\n'.join(completed.stderr.splitlines()[-60:])
        self.assertEqual(completed.returncode, 0, f'стенд ролей упал:\n{tail}')
        self.assertIn('OK', completed.stderr)
