# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 6.22 (вердикт 4.2, WP-06): воркер-сирота не живёт — средствами ОС (Linux: сигнал при смерти
родителя `PR_SET_PDEATHSIG`) и сторожем: поток исполнителя замечает смену родителя и во время долгой задачи, когда
канал никто не ждёт, и завершает процесс."""
import unittest

from kernel.workers.executor import ParentWatch, bind_to_parent_death
from sync.signals import ManualResetEvent
from tests._support import world
from tests.base import ROOT
from tests.contract.sync._support import DEADLINE


class ParentDeathBindingTest(unittest.TestCase):
    @unittest.skipUnless(world.PLATFORM.startswith('linux'), 'PR_SET_PDEATHSIG — механизм Linux')
    def test_linux_worker_asks_the_os_to_kill_it_with_its_parent(self):
        probe = ('import ctypes, signal\n'
                 'from kernel.workers.executor import bind_to_parent_death\n'
                 'bind_to_parent_death()\n'
                 'value = ctypes.c_int()\n'
                 'ctypes.CDLL(None, use_errno=True).prctl(2, ctypes.byref(value), 0, 0, 0)\n'   # PR_GET_PDEATHSIG
                 'print(value.value == signal.SIGKILL)\n')
        out = world.run_process([world.PYTHON, '-c', probe], cwd=ROOT, capture_output=True, text=True, timeout=DEADLINE)
        self.assertEqual(out.stdout.strip(), 'True', out.stderr)

    def test_binding_is_harmless_where_the_os_has_no_such_mechanism(self):
        bind_to_parent_death()                       # на любой платформе — без исключения


class ParentWatchTest(unittest.TestCase):
    def test_watch_ends_the_process_when_the_parent_is_gone(self):
        alive = [True]
        ended = ManualResetEvent('test.orphan.ended')
        watch = ParentWatch(lambda: alive[0], on_orphan=ended.set, period=0.0905)
        watch.start()
        self.addCleanup(watch.stop)
        self.assertFalse(ended.try_wait_for(0.3), 'родитель жив — сторож молчит')
        alive[0] = False
        self.assertTrue(ended.try_wait_for(DEADLINE), 'родителя нет — сторож завершает процесс')
