# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля запуска Python: настоящее ядро с менеджером тулов и настоящий модуль `modules/python_scripts`,
загруженный явной дверью из набора модулей. Скрипты исполняет настоящий процесс CPython; в доп-каталогах фасадов
копии модуля — тестовый щуп `sfs`. Ядро грузит все модули папки набора.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from kernel.entities.meta import AREA_GLOBAL
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

__all__ = ('PythonStandCase', 'MODULE', 'TOOL', 'module_set')

MODULE = 'python_scripts'
TOOL = 'run_python_full'
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
_SET = []
#: Папка тестового фасада-щупа: копия модуля получает её доп-каталогом фасадов.
PROBE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'facades')


def module_set():
    """Папка набора с копией модуля — одна на процесс тестов (правило «один модуль — одна папка на процесс»)."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-python-scripts-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(os.path.join(ROOT, 'modules', MODULE), os.path.join(folder, MODULE),
                        ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        settings = os.path.join(folder, MODULE, 'settings.toml')
        with open(settings, encoding='utf-8') as f:
            text = f.read()
        with open(settings, 'w', encoding='utf-8') as f:
            f.write(text.replace('extra_dirs = []', f'extra_dirs = [{PROBE_DIR!r}]'))
        _SET.append(folder)
    return _SET[0]


class PythonStandCase(ToolsAsyncContractCase):

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_tools_kernel()
        load_modules(self.kernel, module_set(), {MODULE: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.module_state = importlib.import_module(f'modules.{MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def asyncTearDown(self):
        """Выгрузить модуль: подготовка к выгрузке снимает процесс сборки каталога, если тест кончился раньше неё."""
        if self.kernel.is_alive():
            await self.kernel.kernel_shutdown_async(0)
        await super().asyncTearDown()

    async def catalog_ready(self):
        """Каталог пакетов собирается по «все модули загружены» — дождаться его."""
        ok = await self.wait_for(lambda: self.module_state.CATALOG is not None, seconds=60)
        self.assertTrue(ok, 'каталог пакетов собран')
        return self.module_state.CATALOG

    def put(self, name, data):
        with open(os.path.join(self.work, name), 'wb') as f:
            f.write(data)

    def read(self, name):
        with open(os.path.join(self.work, name), 'rb') as f:
            return f.read()

    def launch_tool(self, **arguments):
        return self.launch(self.kernel, self.root, TOOL, tuple(arguments.items()))

    async def call(self, seconds=120, **arguments):
        """Вызвать тул и вернуть (все сообщения ленты, финальное сообщение)."""
        await self.catalog_ready()
        feeds = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module='grab-python')
        launched.append(self.launch_tool(**arguments))
        await self.wait_gone(self.kernel, launched[0], seconds=seconds)
        messages = feeds['feed']
        return messages, messages[-1]

    @staticmethod
    def text_of(message):
        chunks = message.chunks if hasattr(message, 'chunks') else message.chunks_non_atomic()
        return '\n'.join(chunk.text for chunk in chunks if hasattr(chunk, 'text'))

    @staticmethod
    def binaries_of(message):
        chunks = message.chunks if hasattr(message, 'chunks') else message.chunks_non_atomic()
        return [chunk for chunk in chunks if not hasattr(chunk, 'text')]

    @staticmethod
    def script_output(message, kind):
        """Тексты чанков сообщения с глобальной меткой `script_output` = `kind` (письмо сессии графов 02.11)."""
        return [chunk.text for chunk in message.chunks
                if chunk.meta.try_get(AREA_GLOBAL, 'script_output') == (True, kind)]

    @staticmethod
    def meta_of(message, name):
        return {key.name: value for key, value in message.meta}.get(name)
