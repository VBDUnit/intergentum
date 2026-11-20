# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля работы с файлами: настоящее ядро с менеджером тулов и настоящий модуль `modules/files`,
загруженный явной дверью из набора одного модуля. Рабочая папка копии модуля — временный каталог стенда (настоящие
«Документы» стенд не трогает). Стартовые диски поднимаются асинхронно, когда загрузились все модули (их обеспечивает
головной процесс — здесь он сам): опора ждёт их до начала теста.

Сценарий лентовых точек исполняется внутри тела тестового тула `probe` с флагом внешнего взаимодействия: у кадра тела
тула есть активность — по ней маршрутизатор находит «свою» ленту и ленту эмиттера (корневой агент комнаты).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from kernel.entities.chunks import BinaryChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from kernel.entities.message import Message
from kernel.launch_config import LaunchConfiguration
from tests._support.module_packages import load_modules
from tests._support.frames import as_module
from tests._support.waiting import wait_until_async
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase

__all__ = ('FilesStandCase', 'MODULE')

MODULE = 'files'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
_SET = []
#: Сценарий тела тестового тула и его исход: тело зовёт `SCENARIO[0]()` и кладёт значение или исключение.
SCENARIO = []
OUTCOME = {}


def module_set():
    """Папка набора с копией модуля — одна на процесс тестов; рабочая папка копии — свой временный каталог."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-files-')
        atexit.register(shutil.rmtree, folder, True)
        shutil.copytree(SOURCE_DIR, os.path.join(folder, MODULE), ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        workspace = os.path.join(folder, 'workspace')
        os.makedirs(workspace)
        settings = os.path.join(folder, MODULE, 'settings.toml')
        with open(settings, encoding='utf-8') as handle:
            text = handle.read()
        with open(settings, 'w', encoding='utf-8') as handle:
            handle.write(text.replace('override = ""', f'override = {workspace!r}', 1))
        _SET.append((folder, workspace))
    return _SET[0]


async def probe_body():
    """Тело тестового тула: исполнить сценарий стенда в кадре тела тула."""
    try:
        OUTCOME['value'] = await SCENARIO[0]()
    except Exception as error:          # оснастка: исход сценария — данные теста, не поломка тула
        OUTCOME['error'] = error
    return None


class FilesStandCase(ToolsAsyncContractCase):
    #: Настройки ядра стенда поверх тестовых (медленный слой ставит кусок чтения блоков как в жизни).
    KERNEL_OVERRIDES = {}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder, self.workspace = module_set()
        # Папка настроек пользователя — внутри рабочей папки: тулам она видна, и отказ «это файл настроек» проверяем.
        self.settings_dir = os.path.join(self.workspace, '.settings-' + self.id().rsplit('.', 1)[-1])
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.settings_dir),
                                             **self.KERNEL_OVERRIDES)
        load_modules(self.kernel, folder, {MODULE: {'critical': True}})
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)    # выгрузка модуля: тома снимаются
        self.room_id, self.root = self.room(self.kernel)
        self.module_state = importlib.import_module(f'modules.{MODULE}.state')
        vdisks = importlib.import_module(f'modules.{MODULE}.vdisks')
        startup = [vdisks.mount_of(disk.name) for disk in self.module_state.SETTINGS.vdisks.startup]
        await wait_until_async(lambda: all(self.module_state.VDISKS.contains(mount) for mount in startup))
        self.register(self.kernel, 'probe', probe_body, external=True)
        SCENARIO.clear()
        OUTCOME.clear()

    @property
    def emitter_feed(self):
        return f'/mnt/attachments_in_feed_as_files/{self.root.value}'

    @property
    def own_feed(self):
        activity = self.kernel.tools.kernel_get_current_activity_atomic()
        return f'/mnt/attachments_in_feed_as_files/{activity.id.value}'

    @property
    def draft_dir(self):
        return self.own_feed + '/temp'

    def act(self, name):
        return self.kernel.acts.kernel_get_act_atomic(name)

    def attach(self, activity_id, name, extension, data, *, meta=()):
        """Положить в ленту `activity_id` сообщение с одним бинарным чанком под человеческим именем."""
        with as_module('tester'):
            chunk = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
                data, extension=extension, identifier=new_identifier_with_custom_tail(ChunkId, name))
            message = Message((chunk,), author=activity_id)
            for area, key, value in meta:
                message.meta.set(area, key, value)
            self.kernel.activities.kernel_add_message_atomic(activity_id, message)
        return chunk

    async def in_tool(self, scenario, seconds=60):
        """Исполнить `scenario` (корутина без аргументов) в теле тестового тула → (значение, исключение, лента тула)."""
        feeds = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_messages_non_atomic(payload.activity_id)

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module='grab-files')
        SCENARIO.clear()
        OUTCOME.clear()
        SCENARIO.append(scenario)
        launched.append(self.launch(self.kernel, self.root, 'probe', ()))
        await self.wait_gone(self.kernel, launched[0], seconds=seconds)
        return OUTCOME.get('value'), OUTCOME.get('error'), feeds.get('feed', ())

    async def call(self, name, /, seconds=60, **arguments):
        """Вызвать тул модуля от корневой комнаты → текст финального сообщения его ленты."""
        feeds = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module=f'grab-{name}')
        launched.append(self.launch(self.kernel, self.root, name, tuple(arguments.items())))
        await self.wait_gone(self.kernel, launched[0], seconds=seconds)
        last = feeds['feed'][-1]
        return ''.join(chunk.text for chunk in last.chunks if hasattr(chunk, 'text'))

    def write(self, relative, data):
        """Файл стенда в рабочей папке (оснастка пишет напрямую: это подготовка мира, не код модуля)."""
        path = os.path.join(self.workspace, relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as handle:
            handle.write(data if isinstance(data, bytes) else data.encode('utf-8'))
        return path

    @staticmethod
    def binary_names(messages):
        return [chunk.visible_name for message in messages for chunk in message.chunks_non_atomic()
                if isinstance(chunk, BinaryChunk)]
