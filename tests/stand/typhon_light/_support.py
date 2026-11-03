# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля TyphonLight: настоящее ядро с менеджером тулов и настоящий модуль `modules/typhon_light`,
загруженный явной дверью из набора одного модуля (копия папки — одна на процесс тестов: пакет живёт в процессе один
раз, правило менеджера модулей). Зависимостей у модуля нет (арх §3), поэтому в наборе он один. Ленту тула стенд
читает синхронным подписчиком «перед удалением активности» — в этот момент лента ещё жива, как у модуля пересылки.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from kernel.acts.model import ACT_RUN_AFTER, ASYNC_ACT_RUN_AFTER
from kernel.entities.meta import AREA_GLOBAL
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, ToolsAsyncContractCase

__all__ = ('TyphonStandCase', 'MODULE', 'TOOL_FINISHED', 'BEFORE_DELETE', 'ACT_EVENTS')

MODULE = 'typhon_light'
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
ACT_EVENTS = (ACT_RUN_AFTER, ASYNC_ACT_RUN_AFTER)
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
_SET = []


def module_set():
    """Папка набора с копией модуля — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-typhon-light-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET.append(folder)
    return _SET[0]


class TyphonStandCase(ToolsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        load_modules(self.kernel, module_set(), {MODULE: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.lib = importlib.import_module(f'modules.{MODULE}.lib.typhon_light')
        self.module = importlib.import_module(f'modules.{MODULE}.main')
        self.module_state = importlib.import_module(f'modules.{MODULE}.state')

    async def asyncTearDown(self):
        await self.close_pool()
        await super().asyncTearDown()

    async def close_pool(self):
        """Закрыть пул библиотеки задачей модуля — как подготовка к выгрузке: талоны воркеров принадлежат модулю, из
        кадра теста акты над ними отказали бы."""
        ctx = self.module_state.CTX
        if ctx is None or not ctx.is_alive:
            return
        handle = ctx.kernel_spawn_task_non_atomic(self.module.prepare_unload_async, ctx, name='закрытие пула', awaited=True)
        await handle.result_async(lambda: ctx.is_alive)

    async def call(self, name, **arguments):
        """Вызвать тул модуля и вернуть его ленту целиком (кортеж сообщений) на момент перед удалением активности."""
        feeds = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module=f'grab-{name}')
        launched.append(self.launch(self.kernel, self.root, name, tuple(arguments.items())))
        await self.wait_gone(self.kernel, launched[0])
        return feeds['feed']

    async def answer(self, name, **arguments):
        """Финальное сообщение тула (последнее в его ленте)."""
        return (await self.call(name, **arguments))[-1]

    @staticmethod
    def text_of(message):
        return ''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text'))

    @staticmethod
    def script_output(message, kind):
        """Чанки сообщения с глобальной меткой `script_output` = `kind` (письмо сессии графов 02.11)."""
        return [chunk for chunk in message.chunks if chunk.meta.try_get(AREA_GLOBAL, 'script_output') == (True, kind)]

    @staticmethod
    def imported(message):
        """Есть ли у снимка сообщения ключ `import` (глобальная область, реестр 120)."""
        return any(key.name == 'import' and key.area == AREA_GLOBAL for key, _ in message.meta)
