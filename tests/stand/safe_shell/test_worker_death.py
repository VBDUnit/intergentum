# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Исполнитель строки умер — оператор видит причину (трасса `marrow` 09.11: на Windows `run_shell_command` отвечал
«исполнитель упал» на любой строке, а оповещение несло только имена команд — разобрать было нечем).

Смерть настоящая: файл команды модуля падает при загрузке в процессе исполнителя (в процессе теста — грузится: обе
стороны грузят одни файлы, а умереть должен исполнитель). Агенту — прежняя фраза (в причине бывают пути машины);
оповещению `safe_shell.worker_died` — причина целиком: последние слова процесса из его потока ошибок, не первая строка.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from kernel.launch_config import LaunchConfiguration
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.safe_shell._support import MODULE, ShellStandCase


class WorkerDeathTest(ShellStandCase):
    async def asyncSetUp(self):
        await super(ShellStandCase, self).asyncSetUp()
        folder = tempfile.mkdtemp(prefix='fmaos-safe-shell-death-')
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copytree(os.path.join(ROOT, 'modules', MODULE), os.path.join(folder, MODULE),
                        ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        command = os.path.join(folder, MODULE, '.safe_shell', 'patch.py')
        with open(command, encoding='utf-8') as stream:
            source = stream.read()
        with open(command, 'w', encoding='utf-8') as stream:
            stream.write(source + f'\nimport os as _os\nif _os.getpid() != {os.getpid()}:\n'
                                  f'    raise RuntimeError("broken on load in the worker")\n')
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('settings-')))
        load_modules(self.kernel, folder, {MODULE: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.module = importlib.import_module(f'modules.{MODULE}.main')
        self.module_state = importlib.import_module(f'modules.{MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def test_the_operator_gets_the_whole_reason(self):
        answer = self.text_of(await self.call('echo hello', 'echo'))
        self.assertIn('no result', answer)
        self.assertNotIn('broken on load', answer, 'причина — оператору, не агенту')
        [note] = self.notifications(self.kernel, 'safe_shell.worker_died')
        self.assertEqual(note.payload['commands'], ['echo'])
        detail = note.payload['detail']
        self.assertIn('Traceback', detail)
        self.assertIn('broken on load in the worker', detail, 'последние слова процесса — целиком, не первая строка')
