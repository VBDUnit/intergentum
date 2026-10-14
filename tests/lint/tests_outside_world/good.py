# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тест, который ходит во внешний мир помощниками `tests/_support/` (актами ядра — тоже); чистые строковые функции путей —
свои."""
import os
import unittest

from tests._support import world


class HelpedWorldTest(unittest.TestCase):
    def test_file(self):
        path = os.path.join(world.make_temp_dir(), 'x')
        world.write_bytes(path, b'x')
        self.assertTrue(world.exists(path))
        self.assertEqual(world.read_bytes(path), b'x')

    def test_time_pid_and_interpreter(self):
        started = world.monotonic()
        world.sleep(0.01)
        self.assertNotEqual(world.getpid(), 0)
        self.assertGreater(world.monotonic(), started)
        self.assertTrue(world.PYTHON)
        self.assertEqual(world.seeded_random(7).randrange(1), 0)
