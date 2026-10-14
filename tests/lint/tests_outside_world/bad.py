# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тест, который трогает внешний мир напрямую: файлы, время, pid, окружение, процессы, случайность — мимо актов и
мимо помощников `tests/_support/`."""
import os
import random  # НАРУШЕНИЕ
import sys
import tempfile  # НАРУШЕНИЕ
import time  # НАРУШЕНИЕ
import unittest


class DirectWorldTest(unittest.TestCase):
    def test_file(self):
        with open(os.path.join(tempfile.gettempdir(), 'x'), 'wb') as f:  # НАРУШЕНИЕ
            f.write(b'x')
        self.assertTrue(os.path.exists('x'))  # НАРУШЕНИЕ

    def test_time_and_pid(self):
        started = time.monotonic()  # НАРУШЕНИЕ
        time.sleep(0.01)  # НАРУШЕНИЕ
        self.assertNotEqual(os.getpid(), 0)  # НАРУШЕНИЕ
        self.assertGreater(time.monotonic(), started)  # НАРУШЕНИЕ

    def test_environment_and_interpreter(self):
        self.assertIsNone(os.environ.get('NO_SUCH_VARIABLE_1992'))  # НАРУШЕНИЕ
        self.assertTrue(sys.executable)  # НАРУШЕНИЕ
        self.assertEqual(random.Random(7).randrange(1), 0)  # НАРУШЕНИЕ
