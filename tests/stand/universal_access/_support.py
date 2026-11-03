# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля универсального доступа: настоящее ядро с менеджерами тулов и мультимодальности (пул воркеров —
настоящий: извлекатель документов работает в нём), настоящие модули `universal_access`, `files` (рабочая папка копии —
свой временный каталог), `download`, `search`, `documents`, `roles`, `recognizer`, `forwarding` — дочерние вызовы идут
настоящей трассой «печать вызова → распознаватель → ребёнок → пересылка в слот»; поддельные `net` (подставной
HTTP-сервер в памяти стенда скачивания), `inference` (стенда ролей) и модуль `stand_search` с провайдером поиска без
сети (умолчание провайдера в копии `search` — он). Копии модулей — одна на процесс тестов на набор.

Набор «без поставщиков» (`BARE`) — без скачивания, сети, поиска и документов: деградация по поставщикам.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import collections
import importlib
import os
import shutil
import tempfile

from kernel.entities.activity import AgentActivityParams
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.launch_config import LaunchConfiguration
from kernel.tools import TOOL_FINISHED
from tests._support.frames import as_module
from tests._support.module_packages import load_modules
from tests._support.waiting import within
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import ToolsAsyncContractCase
from tests.stand.roles._support import _FAKE_INFERENCE

__all__ = ('AccessStandCase', 'Outcome', 'FULL', 'BARE')

MODULE = 'universal_access'
HERE = os.path.dirname(os.path.abspath(__file__))
DOWNLOAD_HERE = os.path.join(ROOT, 'tests', 'stand', 'download')
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
#: Период грубых часов ядра стенда: секундомеры ожиданий слота тикают быстро.
CLOCK_PERIOD_MS = 50
FULL = ('universal_access', 'files', 'download', 'search', 'documents', 'archives', 'roles', 'recognizer',
        'forwarding')
BARE = ('universal_access', 'files', 'roles', 'recognizer', 'forwarding')
Outcome = collections.namedtuple('Outcome', 'outcome text message meta')
_SETS = {}


def _patch(path, old, new):
    with open(path, encoding='utf-8') as handle:
        text = handle.read()
    assert old in text, f'{path}: нет «{old}»'
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(text.replace(old, new, 1))


def module_set(copies):
    """Папка набора: копии модулей `copies`, подделки; рабочая папка — `workspace`."""
    if copies not in _SETS:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-uaccess-')
        atexit.register(shutil.rmtree, folder, True)
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        for name in copies:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name), ignore=ignore)
        if 'download' in copies:
            shutil.copytree(os.path.join(DOWNLOAD_HERE, 'fake_net'), os.path.join(folder, 'net'), ignore=ignore)
        if 'search' in copies:
            shutil.copytree(os.path.join(HERE, 'stand_search'), os.path.join(folder, 'stand_search'), ignore=ignore)
            _patch(os.path.join(folder, 'search', 'settings.toml'), 'default_provider = "duckduckgo"',
                   'default_provider = "stand"')
        if 'documents' in copies:
            _patch(os.path.join(folder, 'documents', 'settings.toml'), 'system_fonts = true', 'system_fonts = false')
        os.makedirs(os.path.join(folder, 'inference'))
        with open(os.path.join(folder, 'inference', 'main.py'), 'w', encoding='utf-8') as handle:
            handle.write(_FAKE_INFERENCE)
        workspace = os.path.join(folder, 'workspace')
        os.makedirs(workspace)
        _patch(os.path.join(folder, 'files', 'settings.toml'), 'override = ""', f'override = {workspace!r}')
        _SETS[copies] = (folder, workspace)
    return _SETS[copies]


class AccessStandCase(ToolsAsyncContractCase):
    COPIES = FULL

    async def asyncSetUp(self):
        await super().asyncSetUp()
        folder, self.workspace = module_set(self.COPIES)
        for name in os.listdir(self.workspace):
            path = os.path.join(self.workspace, name)
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        self.kernel = self.make_tools_kernel(kernel_clock_period_ms=CLOCK_PERIOD_MS,
                                             launch=LaunchConfiguration(settings_dir=self.tmp_dir('ua-settings-')))
        self.addAsyncCleanup(self._shutdown_pool)
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async)
        names = self.COPIES + (('net', 'stand_search') if 'download' in self.COPIES else ()) + ('inference',)
        table = {name: {'critical': True} for name in names}
        table[MODULE] = {'critical': False}
        report = load_modules(self.kernel, folder, table)
        self.assertEqual(report.failed, {}, 'модули стенда не загрузились')
        self.room_id, self.root = self.room(self.kernel)
        self.net = importlib.import_module('modules.net.main') if 'download' in self.COPIES else None
        self.state = importlib.import_module(f'modules.{MODULE}.state')
        self._last, self._finished = {}, {}
        self.subscribe(self.kernel, BEFORE_DELETE, self._keep_last, module='stand-last')
        self.subscribe(self.kernel, TOOL_FINISHED, self._keep_finished, module='stand-finished')

    async def _shutdown_pool(self):
        await within(self.kernel.multimodal.shutdown_pool_async(emergency=True))

    def _keep_last(self, payload):
        if payload.last_message is not None:
            self._last[payload.activity_id] = payload.last_message

    def _keep_finished(self, payload):
        self._finished[payload.activity_id] = payload

    # --- агент и тулы ---

    def agent(self):
        with as_module('tester'):
            return self.kernel.activities.kernel_create_agent_activity_atomic(self.room_id, AgentActivityParams())

    def attach(self, agent, data, name, extension, hint=None):
        """Вложение беседы: бинарный чанк с видимым именем `name.extension` в ленте агента."""
        from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
        acts = self.kernel.activities
        with as_module('tester'):
            chunk = acts.kernel_create_binary_chunk_from_bytes_atomic(
                data, type_hint=hint, extension=extension, identifier=new_identifier_with_custom_tail(ChunkId, name))
            acts.kernel_add_message_atomic(agent, Message((TextChunk('attachment'), chunk), author=self.root))
        return chunk

    async def tool(self, emitter_id, name, **arguments):
        """Запустить тул от имени «распознавателя» и дождаться его смерти → `Outcome`."""
        activity_id = self.launch(self.kernel, emitter_id, name, tuple(arguments.items()))
        await self.wait_gone(self.kernel, activity_id, seconds=120)
        message = self._last.get(activity_id)
        text = ''.join(chunk.text for chunk in message.chunks_non_atomic() if hasattr(chunk, 'text')) if message else ''
        meta = {}
        for key in ('import', 'source'):
            found, value = message.meta.find_visible(key) if message is not None else (False, None)
            if found:
                meta[key] = value
        return Outcome(self._finished[activity_id].outcome, text, message, meta)

    async def open(self, agent, sources, **arguments):
        return await self.tool(agent, 'open', sources=sources, **arguments)

    async def fetch(self, agent, sources, **arguments):
        return await self.tool(agent, 'fetch', sources=sources, **arguments)

    # --- мир стенда ---

    def path(self, *parts):
        return os.path.join(self.workspace, *parts)

    def write(self, data, *parts):
        os.makedirs(os.path.dirname(self.path(*parts)), exist_ok=True)
        with open(self.path(*parts), 'wb') as handle:
            handle.write(data)

    def serve(self, url, **resource):
        self.net.SERVER[url] = resource
        return url

    def pdf(self, markdown):
        engine = importlib.import_module('modules.documents.engine')
        return engine.create(markdown, to='pdf', profile='gost-7.32')

    def codes(self, code):
        return [n for n in self.notifications(self.kernel, code)]
