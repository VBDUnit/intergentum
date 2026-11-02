# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд прав ролей модуля изображений — обёртка: сценарий `scenario_rights.py` идёт в отдельном интерпретаторе (он
грузит несколько модулей разом из своей папки, а копия пакета модуля в процессе тестов одна — правило «один модуль —
одна папка на процесс»; стенды картинок держат свою копию модуля).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import unittest

from tests._support import world
from tests.base import ROOT

DEADLINE = 900


class ImagesRightsStandTest(unittest.TestCase):
    def test_rights_stand_passes_in_its_own_interpreter(self):
        completed = world.run_process([world.PYTHON, '-m', 'unittest', 'discover', '-s', 'tests/stand/images',
                                       '-p', 'scenario_rights.py', '-t', '.'], cwd=ROOT, capture_output=True,
                                      text=True, timeout=DEADLINE)
        tail = '\n'.join(completed.stderr.splitlines()[-80:])
        self.assertEqual(completed.returncode, 0, f'стенд прав картинок упал:\n{tail}')
        self.assertIn('OK', completed.stderr)
