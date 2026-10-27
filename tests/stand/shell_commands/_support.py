# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля запуска команд оболочки: настоящее ядро с менеджером тулов и настоящий модуль
`modules/shell_commands`, загруженный явной дверью из набора одного модуля (зависимостей у модуля нет, арх §3).
Команды исполняет настоящий `bash` контейнера.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

__all__ = ('ShellStandCase', 'MODULE', 'TOOL')

MODULE = 'shell_commands'
TOOL = 'run_shell_command_full'
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
_SET = []


def module_set():
    """Папка набора с копией модуля — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-shell-commands-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class ShellStandCase(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        load_modules(self.kernel, module_set(), {MODULE: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.module = importlib.import_module(f'modules.{MODULE}.main')
        self.module_state = importlib.import_module(f'modules.{MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    def put(self, name, data):
        with open(os.path.join(self.work, name), 'wb') as f:
            f.write(data)

    async def call(self, command, *, shell=None, working_directory=None, file_hash=None):
        """Вызвать тул и вернуть (все сообщения ленты, финальное сообщение)."""
        feeds = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module='grab-shell')
        arguments = [('command', command)]
        if shell is not None:
            arguments.append(('shell', shell))
        if working_directory is not None:
            arguments.append(('working_directory', working_directory))
        if file_hash is not None:
            arguments.append(('file_hash', file_hash))
        launched.append(self.launch(self.kernel, self.root, TOOL, tuple(arguments)))
        await self.wait_gone(self.kernel, launched[0], seconds=30)
        messages = feeds['feed']
        return messages, messages[-1]

    @staticmethod
    def text_of(message):
        return '\n'.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))

    def feed_text(self, messages):
        return '\n'.join(self.text_of(m) for m in messages)

    @staticmethod
    def meta_of(message, name):
        return {key.name: value for key, value in message.meta}.get(name)
