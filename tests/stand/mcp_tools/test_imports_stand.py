# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Импорт конфигов чужих клиентов и слежение за файлами (ТЗ модуля М5–М6; Р4, Р12): найденный клиент — выключенная
сущность `[imports.<клиент>]` (его серверы не подключаются, в состоянии — их имена); включили — серверы подключаются, статус «подключено»; правка
файла конфигов на ходу — новый сервер поднимается, изменённый переподнимается, пропавший снимается вместе с
аватарами. Домашняя папка — временная (подмена окружения на время теста)."""
import contextlib
import importlib
import json
import os
import shutil
import tempfile

from kernel.file_watch.watcher import MODE_NATIVE, MODE_POLLING
from tests._support import world
from tests.stand.mcp_tools._support import McpStandCase, module_dir, server_entry

ECHO = server_entry()


class ImportsTest(McpStandCase):
    OVERRIDES = {('configs', 'discover'): True}

    async def asyncSetUp(self):
        self.home = tempfile.mkdtemp(prefix='fmaos-mcp-home-')
        self.addCleanup(shutil.rmtree, self.home, True)
        for folder, name, server in (('.lmstudio', 'mcp.json', 'lm'), ('.cursor', 'mcp.json', 'cur')):
            os.makedirs(os.path.join(self.home, folder))
            with open(os.path.join(self.home, folder, name), 'w', encoding='utf-8') as stream:
                json.dump({'mcpServers': {server: ECHO}}, stream)
        stack = contextlib.ExitStack()
        stack.enter_context(world.env_override('HOME', self.home))
        stack.enter_context(world.env_override('XDG_CONFIG_HOME', os.path.join(self.home, '.config')))
        self.addCleanup(stack.close)
        await super().asyncSetUp()

    def settings_text(self):
        return self.current_text()

    async def test_found_clients_are_disabled_until_enabled(self):
        found = await self.wait_for(lambda: '[imports.lmstudio]' in self.settings_text()
                                    and '[imports.cursor]' in self.settings_text())
        self.assertTrue(found, self.settings_text()[-600:])
        self.assertIn('title = "LM Studio"', self.settings_text(), 'человеческое название клиента')
        manager = importlib.import_module('modules.mcp_tools.state').MANAGER
        self.assertEqual(manager.order, ('ref',), 'серверы выключенного импорта не подключаются')
        self.assertTrue(await self.wait_for(lambda: 'found, off — servers: lm' in self.settings_text()
                                            and 'found, off — servers: cur' in self.settings_text()),
                        'в состоянии выключенного — имена серверов его файла (решение владельца 30.10)')
        await self.write_settings_async({('imports', 'lmstudio', 'enabled'): True})
        await self.wait_tools('mcp_echo')
        self.assertEqual(dict(self.tool('mcp_echo').meta)['mcp.config'], 'lm')
        self.assertTrue(await self.wait_for(lambda: 'servers connected: 1 — lm (' in self.settings_text()
                                            and 'echo' in self.settings_text().split('servers connected: 1 — lm (')[1]
                                            .split(')')[0]), 'статус включённого — сервер с его тулами')
        self.assertEqual(manager.order, ('ref', 'lm'))


class WatchTest(McpStandCase):
    OVERRIDES = {('stdio', 'kill_grace_sec'): 1}

    def write_config(self, servers):
        with open(os.path.join(module_dir(), 'mcp.json'), 'w', encoding='utf-8') as stream:
            json.dump({'mcpServers': servers}, stream)

    async def test_config_edits_apply_on_the_fly(self):
        module_state = importlib.import_module('modules.mcp_tools.state')
        manager = module_state.MANAGER
        # Наблюдатель ядра ставит наблюдение первым тактом (`fs_watch_tick_ms`): правка раньше него не видна никому.
        self.assertTrue(await self.wait_for(lambda: module_state.WATCHERS and all(
            watcher.mode in (MODE_NATIVE, MODE_POLLING) for watcher in module_state.WATCHERS)), 'наблюдение поставлено')
        self.write_config({'ref': ECHO, 'second': ECHO})
        await self.wait_tools('mcp_echo')
        self.assertEqual(dict(self.tool('mcp_echo').meta)['mcp.config'], 'second')
        first_pid = manager.record('second').connection.transport.pid
        self.write_config({'ref': ECHO, 'second': server_entry('--no-extras')})
        self.assertTrue(await self.wait_for(lambda: manager.record('second').connection is not None and
                                            manager.record('second').connection.transport.pid != first_pid),
                        'сменились аргументы — сервер переподнят')
        self.write_config({'ref': ECHO})
        self.assertTrue(await self.wait_for(lambda: not self.kernel.tools.kernel_tool_exists_atomic('mcp_echo')),
                        'пропавший сервер — аватары сняты')
        self.assertEqual(manager.order, ('ref',))
        finished, texts, _ = await self.call('echo', text='жив')
        self.assertEqual(texts[-1], 'жив', 'оставшийся сервер не тронут')


class RerunTest(McpStandCase):
    """Слияние запросов работы (`servers/rerun.py`): запрос во время прохода — ещё проход, после выхода — новый
    исполнитель; ни один запрос не теряется."""
    WAIT_FOR = ()

    def test_requests_are_merged_and_never_lost(self):
        rerun = importlib.import_module('modules.mcp_tools.servers.rerun').Rerun()
        self.assertTrue(rerun.request(), 'первый запрос запускает исполнителя')
        self.assertFalse(rerun.request(), 'второй — сливается')
        mark = rerun.begin()
        self.assertFalse(rerun.request(), 'запрос во время прохода')
        self.assertFalse(rerun.finish(mark), 'запрос за проход — ещё проход')
        mark = rerun.begin()
        self.assertTrue(rerun.finish(mark), 'тихий проход — выход')
        self.assertTrue(rerun.request(), 'после выхода — новый исполнитель')
        rerun.abandon()
        self.assertTrue(rerun.request(), 'брошенный исполнитель не держит запросы')


class SettingsWriteFailureTest(ImportsTest):
    """Записать свои настройки нельзя (песочница с закрытой папкой настроек, 03.11): поиск клиентов не роняет модуль —
    WARNING `mcp_tools.settings_write_failed`, исключения нет, модуль жив."""
    OVERRIDES = {}

    async def test_found_client_with_unwritable_settings_is_a_warning(self):
        path = self.current_path()
        if os.path.exists(path):
            os.remove(path)
        os.makedirs(path)                              # на месте файла — папка: чтение и запись — OSError
        manager = importlib.import_module('modules.mcp_tools.state').MANAGER
        await manager.discover_async()
        warned = self.notifications(self.kernel, code='mcp_tools.settings_write_failed')
        self.assertTrue(warned)
        self.assertTrue(self.kernel.modules.kernel_module_exists_atomic('mcp_tools'))
        os.rmdir(path)

    test_found_clients_are_disabled_until_enabled = None
