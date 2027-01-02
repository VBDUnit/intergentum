# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля безопасной оболочки: настоящее ядро с менеджером тулов и настоящий модуль `modules/safe_shell`,
загруженный явной дверью из набора одного модуля (зависимостей у модуля нет, арх §3). Файлы для команд стенд кладёт во
временную папку и объявляет её аргументом `paths`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from kernel.entities.meta import AREA_GLOBAL
from kernel.launch_config import LaunchConfiguration
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

__all__ = ('ShellStandCase', 'MODULE')

MODULE = 'safe_shell'
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
_SET = []


def module_set():
    """Папка набора с копией модуля — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-safe-shell-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class ShellStandCase(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.tmp_dir('settings-')))
        load_modules(self.kernel, module_set(), {MODULE: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.module = importlib.import_module(f'modules.{MODULE}.main')
        self.module_state = importlib.import_module(f'modules.{MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def asyncTearDown(self):
        await self.close_host()
        await super().asyncTearDown()

    async def close_host(self):
        """Закрыть хост модуля задачей модуля — как подготовка к выгрузке: талоны процессов оболочки принадлежат
        модулю, из кадра теста акты над ними отказали бы. Модуль уже выгружен — закрывать нечего."""
        ctx = self.module_state.CTX
        if ctx is None or not ctx.is_alive:
            return
        handle = ctx.kernel_spawn_task_non_atomic(self.module.prepare_unload_async, ctx, name='закрытие хоста',
                                                  awaited=True)
        await handle.result_async(lambda: ctx.is_alive)

    def put(self, name, data):
        with open(os.path.join(self.work, name), 'wb') as f:
            f.write(data)

    def read(self, name):
        with open(os.path.join(self.work, name), 'rb') as f:
            return f.read()

    async def call(self, line, commands, paths=None, *, attachments=None):
        """Вызвать `run_shell_command` и вернуть финальное сообщение его ленты."""
        feeds = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module='grab-shell')
        arguments = [('line', line)]
        if commands is not None:
            arguments.append(('commands', commands))
        if attachments is not None:
            arguments.append(('attachments', attachments))
        if paths is not None:
            arguments.append(('paths', paths))
        launched.append(self.launch(self.kernel, self.root, 'run_shell_command', tuple(arguments)))
        await self.wait_gone(self.kernel, launched[0])
        self.messages = feeds['feed']
        return feeds['feed'][-1]

    @staticmethod
    def text_of(message):
        return '\n'.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))

    @staticmethod
    def script_output(message, kind):
        """Тексты чанков сообщения с глобальной меткой `script_output` = `kind` (письмо сессии графов 02.11)."""
        return [chunk.text for chunk in message.chunks
                if chunk.meta.try_get(AREA_GLOBAL, 'script_output') == (True, kind)]

    def local_stdout(self):
        return [s for m in self.messages if self.meta_of(m, 'no_forward')
                for s in self.script_output(m, 'stdout')]

    @staticmethod
    def meta_of(message, name):
        return {key.name: value for key, value in message.meta}.get(name)
