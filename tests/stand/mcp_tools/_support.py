# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора стенда модуля `mcp_tools` (ТЗ модуля §5): настоящее ядро с менеджером тулов, настоящий модуль
`modules/mcp_tools`, загруженный явной дверью из набора одного модуля (копия папки — одна на процесс тестов).
Внешний мир — настоящий: эталонный сервер MCP — дочерний процесс на stdlib (`fixtures/reference_server.py`).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import json
import os
import shutil
import sys
import tempfile

from kernel.launch_config import LaunchConfiguration
from tests._support.frames import as_module
from tests._support.settings import current_settings_path, write_settings_async
from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.contract.kernel.tools_manager._support import TOOL_FINISHED, ToolsAsyncContractCase

__all__ = ('McpStandCase', 'as_module', 'MODULE', 'PYTHON', 'SERVER', 'module_set', 'server_entry')

MODULE = 'mcp_tools'
SOURCE_DIR = os.path.join(ROOT, 'modules', MODULE)
FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures')
SERVER = os.path.join(FIXTURES, 'reference_server.py')
PYTHON = sys.executable
BEFORE_DELETE = 'before_kernel_delete_activity_atomic'
#: Срок ожиданий стенда: эталонный сервер поднимается за десятки миллисекунд; 20 с — запас на нагруженную машину CI.
STAND_DEADLINE = 20.0
_SET = {}
#: Модули-спутники набора этого процесса (`net` — у сценариев HTTP, они идут отдельным интерпретатором).
COMPANIONS = []


def module_set():
    """Папка набора с копией модуля (и спутников процесса) — одна на процесс тестов (навык `modules` §15а: один
    модуль — одна папка на процесс)."""
    if 'folder' not in _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-mcp-')
        atexit.register(shutil.rmtree, folder, True)
        for name in [MODULE] + COMPANIONS:
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SET['folder'] = folder
    return _SET['folder']


def module_dir():
    return os.path.join(module_set(), MODULE)


def server_entry(*flags, **fields):
    """Запись сервера `mcpServers` для эталонного сервера с ключами запуска."""
    entry = {'command': PYTHON, 'args': [SERVER] + list(flags)}
    entry.update(fields)
    return entry


def write_settings(overrides, tail=''):
    """`settings.toml` копии модуля: стоковый текст с заменой значений `{(секция, ключ): значение}` и хвостом таблиц
    (точечные настройки `[tools.rename.<сервер>]` и подобные). Таблица хвоста, которая в стоковом тексте уже есть
    (пустая `[configs.prefix]`), вливается строками под стоковый заголовок — TOML не даёт объявить её дважды."""
    with open(os.path.join(SOURCE_DIR, 'settings.toml'), encoding='utf-8') as stream:
        lines = stream.read().splitlines()
    section = None
    left = dict(overrides)
    for index, line in enumerate(lines):
        if line.startswith('['):
            section = line.strip('[]')
        key = line.partition(' = ')[0]
        if (section, key) in left:
            lines[index] = f'{key} = ' + json.dumps(left.pop((section, key)))
    if left:
        raise KeyError(f'нет таких настроек mcp_tools: {sorted(left)}')
    rest = []
    header = None
    for line in tail.splitlines():
        if line.startswith('['):
            header = line if line in lines else None
            if header is None:
                rest.append(line)
        elif header is not None and line.strip():
            lines.insert(lines.index(header) + 1, line)
        else:
            rest.append(line)
    with open(os.path.join(module_dir(), 'settings.toml'), 'w', encoding='utf-8') as stream:
        stream.write('\n'.join(lines) + '\n' + '\n'.join(rest) + '\n')


def write_file(name, text):
    path = os.path.join(module_dir(), name)
    with open(path, 'w', encoding='utf-8') as stream:
        stream.write(text)
    return path


class McpStandCase(ToolsAsyncContractCase):
    #: Правки настроек этого класса тестов: `{(секция, ключ): значение}`; хвост таблиц — `SETTINGS_TAIL`.
    OVERRIDES = {}
    SETTINGS_TAIL = ''
    #: Текущий файл настроек модуля в папке настроек до загрузки (то, что вписал человек; секреты — только сюда:
    #: вписанное в файл умолчаний ядро не использует).
    CURRENT = ''
    #: Серверы своего `mcp.json`: имя → запись.
    SERVERS = {'ref': server_entry()}
    #: Дополнительные файлы в папке модуля (чужие конфиги): имя → текст.
    FILES = {}
    #: Ждать ли подъёма серверов в `asyncSetUp` (по именам аватаров).
    WAIT_FOR = ('echo',)

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.log_dir = tempfile.mkdtemp(prefix='fmaos-mcp-log-')
        self.addCleanup(shutil.rmtree, self.log_dir, True)
        # Поиск чужих клиентов — только где тест его ждёт: иначе он нашёл бы настоящие конфиги домашней папки машины.
        write_settings({('configs', 'discover'): False, **self.OVERRIDES}, self.SETTINGS_TAIL)
        write_file('mcp.json', json.dumps({'mcpServers': self.servers()}, indent=2))
        for name, text in self.FILES.items():
            write_file(name, text)
        self.settings_dir = self.tmp_dir('mcp-settings-')
        if self.CURRENT:
            os.makedirs(os.path.dirname(self.current_path()))
            with open(self.current_path(), 'w', encoding='utf-8') as stream:
                stream.write(self.CURRENT)
        self.kernel = self.make_tools_kernel(launch=LaunchConfiguration(settings_dir=self.settings_dir))
        table = {name: {'critical': True} for name in [MODULE] + COMPANIONS}
        load_modules(self.kernel, module_set(), table)
        # Штатная выгрузка в конце: модуль останавливает серверы (иначе процессы ждут сборщика).
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)
        self.room_id, self.root = self.room(self.kernel)
        if self.WAIT_FOR:
            await self.wait_tools(*self.WAIT_FOR)

    def servers(self):
        return self.SERVERS

    def current_path(self):
        return current_settings_path(self.settings_dir, MODULE)

    def current_text(self):
        """Текущий файл настроек модуля (то, что записали модуль и окно); нет файла — пусто."""
        if not os.path.exists(self.current_path()):
            return ''
        with open(self.current_path(), encoding='utf-8') as stream:
            return stream.read()

    async def write_settings_async(self, changes):
        return await write_settings_async(self.kernel, MODULE, changes)

    def log_path(self, name='ref'):
        return os.path.join(self.log_dir, f'{name}.jsonl')

    def received(self, name='ref'):
        """Сообщения, которые получил эталонный сервер (журнал `--log`)."""
        path = self.log_path(name)
        if not os.path.exists(path):
            return []
        with open(path, encoding='utf-8') as stream:
            return [json.loads(line) for line in stream if line.strip()]

    def tool(self, name):
        return self.kernel.tools.kernel_get_tool_info_atomic(name) if self.kernel.tools.kernel_tool_exists_atomic(
            name) else None

    async def wait_tools(self, *names, seconds=STAND_DEADLINE):
        ok = await self.wait_for(lambda: all(self.kernel.tools.kernel_tool_exists_atomic(name) for name in names),
                                 seconds)
        self.assertTrue(ok, f'аватары {names} не появились за {seconds} с')

    async def call(self, name, **arguments):
        """Вызвать тул и вернуть (нагрузку «завершила исполнение», тексты сообщений ленты, сообщения ленты)."""
        feeds = {}
        launched = []

        def grab(payload):
            if launched and payload.activity_id == launched[0]:
                feeds['feed'] = self.kernel.activities.kernel_get_feed_snapshot_non_atomic(payload.activity_id).messages

        self.subscribe(self.kernel, BEFORE_DELETE, grab, module=f'grab-{name}-{len(feeds)}')
        finished = self.collect(self.kernel, TOOL_FINISHED, module=f'watch-{name}')
        launched.append(self.launch(self.kernel, self.root, name, tuple(arguments.items())))
        await self.wait_gone(self.kernel, launched[0], STAND_DEADLINE)
        mine = [payload for payload in finished if payload.activity_id == launched[0]]
        messages = feeds.get('feed', ())
        texts = [''.join(chunk.text for chunk in message.chunks if hasattr(chunk, 'text')) for message in messages]
        return mine[0], texts, messages
