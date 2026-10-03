# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11в, записка §2: путь интерпретатора для запуска воркера — факт окружения процесса, узнаётся актом
`sys.executable` (как `sys.platform`), а не голым `sys.executable` в ядре."""
import sys

from kernel.acts import names
from tests.contract.kernel.worker_pool._support import WorkerCase, as_module


class ExecutableActTest(WorkerCase):
    def test_act_reports_the_running_interpreter(self):
        kernel = self.make_transport_kernel()
        with as_module('owner'):
            path = kernel.acts.kernel_get_act_atomic(names.EXECUTABLE_ACT_NAME).run().value
        self.assertEqual(names.EXECUTABLE_ACT_NAME, 'sys.executable')
        self.assertEqual(path, sys.executable)
