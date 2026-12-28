# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Интеграция модуля работы с файлами с исполнителями кода (TyphonHeavy, Python-скрипты, безопасная оболочка):
сценарий `integration_scenario.py` в отдельном процессе тестов — в общем процессе имена пакетов этих модулей уже
заняты копиями их собственных стендов («один модуль — одна папка на процесс»).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import sys
import unittest

from tests._support import world
from tests.base import ROOT, FmaosTestCase

#: Потолок дочернего прогона, секунды: несколько запусков интерпретатора и сборка каталогов пакетов на медленной машине.
CHILD_DEADLINE = 100


class ExecutorsIntegration(FmaosTestCase):
    def test_executors_see_feed_points(self):
        done = world.run_process([sys.executable, '-m', 'unittest', 'tests.stand.files.integration_scenario'],
                                 cwd=ROOT, capture_output=True, text=True, timeout=CHILD_DEADLINE)
        self.assertEqual(done.returncode, 0, done.stderr[-4000:])
        self.assertIn('Ran 11 tests', done.stderr)


if __name__ == '__main__':
    unittest.main()
