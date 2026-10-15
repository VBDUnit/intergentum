# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.16 §3 п.7 и слой 3 перехвата (080 §2 п.3): `sys.excepthook` и обработчик исключений цикла ставит до-ядерный
`main`, не ядро — в `kernel/` их нет (AST); ядро даёт только функции, которые `main` вешает; ядро мертво — stderr.
Строгий режим — настройка ядра, по умолчанию выключена; политики `main` читает по аргументу запуска."""
import ast
import asyncio
import os
import sys

from kernel.errors import ErrorKind
from kernel.launch_config import LaunchConfiguration
from kernel.settings import KernelSettings
from tests.base import ROOT
from tests._support import world
from tests.contract.kernel.errors_and_guards._support import ErrorsAsyncContractCase, ErrorsContractCase
from tests.contract.sync._support import DEADLINE
from tests._support.waiting import wait_until_async

FORBIDDEN_ATTRIBUTES = {'excepthook', 'set_exception_handler'}


class KernelHasNoProcessHooksTest(ErrorsContractCase):
    def test_no_excepthook_and_no_loop_exception_handler_in_kernel(self):
        offenders = []
        paths = [os.path.join(folder, name) for folder, _dirs, files in world.walk(os.path.join(ROOT, 'kernel'))
                 for name in files if name.endswith('.py')]
        for path in paths:
            tree = ast.parse(world.read_text(path), path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr in FORBIDDEN_ATTRIBUTES:
                    offenders.append(f'{os.path.relpath(path, ROOT)}:{node.lineno} {node.attr}')
        self.assertEqual(offenders, [], 'процесс-глобальные ловушки ставит `main` (070 §8; 080 §2 п.3)')


class StrictSettingTest(ErrorsContractCase):
    def test_strict_errors_is_off_by_default_and_boolean(self):
        self.assertFalse(KernelSettings().strict_errors)
        self.assertTrue(KernelSettings(strict_errors=True).strict_errors)
        with self.assertRaises(ValueError):
            KernelSettings(strict_errors='yes')

    def test_test_kernels_run_strict(self):
        """Тесты исполняются в строгом режиме (080 §2), обычный режим — отдельные тесты, которые просят его явно."""
        from tests.contract.kernel.kernel_lock_and_context._support import settings
        self.assertTrue(settings().strict_errors)


class LaunchArgumentTest(ErrorsContractCase):
    def test_error_processing_path_is_a_launch_argument_and_goes_to_children(self):
        config = LaunchConfiguration.parse(['--error_processing=/etc/system/error_processing.toml'])
        self.assertEqual(config.error_processing_path, '/etc/system/error_processing.toml')
        self.assertIn('--error_processing=/etc/system/error_processing.toml', config.child_arguments(globals_segment=None, kernel_language=None))


class MainHooksTest(ErrorsAsyncContractCase):
    async def test_main_installs_kernel_handlers_and_they_report(self):
        from launch.main import install_error_hooks
        kernel = self.make_errors_kernel(strict=True, error_policies={'kinds': {
            'internal_kernel_error': {'critical': 'log'}, 'background_task_error': {'noncritical': 'log'}}})
        loop = asyncio.get_running_loop()
        previous_hook, previous_handler = sys.excepthook, loop.get_exception_handler()
        self.addCleanup(setattr, sys, 'excepthook', previous_hook)
        self.addCleanup(loop.set_exception_handler, previous_handler)
        install_error_hooks(kernel, loop)
        try:
            raise ArithmeticError('мимо всех слоёв')
        except ArithmeticError as error:
            sys.excepthook(type(error), error, error.__traceback__)
        self.assertEqual(self.one_report(ErrorKind.INTERNAL_KERNEL_ERROR).error_type, 'ArithmeticError')

        def stray():
            raise BufferError('сырой обратный вызов цикла')
        # Сырой обратный вызов цикла — не дверь модуля: контекста задачи у него нет, виновник — ядро.
        loop.call_soon(stray)
        self.assertTrue(await wait_until_async(
            lambda: [r for r in self.reports_of(ErrorKind.INTERNAL_KERNEL_ERROR) if r.error_type == 'BufferError'],
            DEADLINE))
