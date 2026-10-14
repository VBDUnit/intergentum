# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11в, записка §2; арх 041_builtin домен `sys`: путь интерпретатора для запуска воркера — факт окружения
процесса, узнаётся актом `sys.executable` один раз при запуске ядра, хранится свойством `Kernel.executable`, дальше
читается из него (арх 040: неизменное значение внешней среды — один раз актом)."""

from kernel.acts import names
from tests._support import world
from tests.contract.kernel.worker_pool._support import WorkerCase, as_module


class ExecutableActTest(WorkerCase):
    def test_act_reports_the_running_interpreter(self):
        kernel = self.make_transport_kernel()
        with as_module('owner'):
            path = kernel.acts.kernel_get_act_atomic(names.EXECUTABLE_ACT_NAME).run().value
        self.assertEqual(names.EXECUTABLE_ACT_NAME, 'sys.executable')
        self.assertEqual(path, world.PYTHON)

    def test_kernel_reads_the_interpreter_path_once_into_a_property(self):
        kernel = self.make_transport_kernel()
        self.assertEqual(kernel.executable, world.PYTHON)
        with self.assertRaises(AttributeError):
            kernel.executable = '/другой/интерпретатор'

