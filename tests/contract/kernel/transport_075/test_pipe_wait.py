# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 4.11 (TRN-08; вердикт 3.3): ожидание данных в трубе — один лист без ядра на обе стороны.
Канал процесса без ядра и тела актов `stdio.*` зовут один и тот же лист, своих копий платформенного кода у них
нет; сам лист не тянет ничего из системы."""
import ast
import os

from kernel.transport import pipe_wait
from tests._support import world
from tests.base import FmaosTestCase

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(world.abspath(__file__))))))
LEAF = os.path.join(ROOT, 'kernel', 'transport', 'pipe_wait.py')
CALLERS = (os.path.join(ROOT, 'kernel', 'transport', 'channel.py'),
           os.path.join(ROOT, 'kernel', 'acts', 'builtin', 'stdio', '__init__.py'))
REPO_ROOTS = ('kernel', 'sync', 'modules', 'launch', 'tools', 'tests')
#: Таймаут пустой трубы: короткий, но заметно больше шага опроса Windows.
TIMEOUT = 0.0905


def _tree(path):
    return ast.parse(world.read_bytes(path))


class PipeWaitTest(FmaosTestCase):
    def setUp(self):
        self._read, self._write = world.pipe()
        self.addCleanup(self._close)

    def _close(self):
        for fd in (self._read, self._write):
            if fd is not None:
                world.close_fd(fd)

    def test_empty_pipe_waits_the_timeout_and_says_no(self):
        started = world.monotonic()
        self.assertFalse(pipe_wait.wait_readable(self._read, TIMEOUT))
        self.assertGreaterEqual(world.monotonic() - started, TIMEOUT * 0.9)

    def test_data_in_pipe_says_yes(self):
        world.write_fd(self._write, b'\x19\x92')
        self.assertTrue(pipe_wait.wait_readable(self._read, TIMEOUT))

    def test_closed_writer_says_yes_and_read_gives_end_of_stream(self):
        world.close_fd(self._write)
        self._write = None
        self.assertTrue(pipe_wait.wait_readable(self._read, TIMEOUT))
        self.assertEqual(world.read_fd(self._read, 1), b'')

    def test_leaf_imports_nothing_of_the_system(self):
        for node in ast.walk(_tree(LEAF)):
            names = ([alias.name for alias in node.names] if isinstance(node, ast.Import)
                     else [node.module or ''] if isinstance(node, ast.ImportFrom) else [])
            for name in names:
                self.assertNotIn(name.split('.')[0], REPO_ROOTS, f'лист ожидания трубы импортирует {name}')

    def test_callers_have_no_own_copy_of_the_wait(self):
        for path in CALLERS:
            own = [node.name for node in ast.walk(_tree(path))
                   if isinstance(node, ast.FunctionDef) and 'wait_readable' in node.name]
            self.assertEqual(own, [], f'{path}: своя копия ожидания трубы')
            constants = [target.id for node in ast.walk(_tree(path)) if isinstance(node, ast.Assign)
                         for target in node.targets if isinstance(target, ast.Name) and target.id == 'PEEK_STEP']
            self.assertEqual(constants, [], f'{path}: свой шаг опроса Windows')
