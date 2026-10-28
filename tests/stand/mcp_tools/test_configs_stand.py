# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конфиги и правила аватаров на живых серверах (арх §2, §7, §13; ТЗ модуля §4.1): форматы всех клиентов в списке
`[configs].files`, «кто первый встал» по порядку файлов (не по скорости подъёма), каскад имён (своё имя, префикс,
`mcp_`), каскад обязательности и порог `optional_over`, мусор в выводе сервера, битые и повторные записи."""
import importlib
import json
import os

from tests.stand.mcp_tools._support import PYTHON, SERVER, STAND_DEADLINE, McpStandCase, as_module, module_dir, server_entry

VSCODE = json.dumps({'servers': {'vs': {'type': 'stdio', 'command': PYTHON, 'args': [SERVER, '--no-extras']}}})
ZED = '// zed settings\n' + json.dumps({'context_servers': {'zed': {'command': {'path': PYTHON, 'args': [SERVER]}}}})
CODEX = f'[mcp_servers.codex]\ncommand = {json.dumps(PYTHON)}\nargs = [{json.dumps(SERVER)}]\n'
CONTINUE_YAML = f'name: blocks\nmcpServers:\n  - name: cont\n    command: {json.dumps(PYTHON)}\n' \
                f'    args: [{json.dumps(SERVER)}]\n'


class FormatsTest(McpStandCase):
    """Пять форматов в одном списке; первый файл медленный, но имена — его."""
    OVERRIDES = {('configs', 'files'): ['mcp.json', 'vscode.json', 'zed.json', 'codex.toml', 'continue.yaml']}
    SERVERS = {'first': server_entry('--delay', '0.5')}
    FILES = {'vscode.json': VSCODE, 'zed.json': ZED, 'codex.toml': CODEX, 'continue.yaml': CONTINUE_YAML}
    WAIT_FOR = ('echo', 'mcp_echo', 'mcp_echo1', 'mcp_echo2', 'mcp_echo3')

    async def test_all_formats_and_first_wins(self):
        owners = {name: dict(self.tool(name).meta)['mcp.config']
                  for name in ('echo', 'mcp_echo', 'mcp_echo1', 'mcp_echo2', 'mcp_echo3')}
        self.assertEqual(owners, {'echo': 'first', 'mcp_echo': 'vs', 'mcp_echo1': 'zed', 'mcp_echo2': 'codex',
                                  'mcp_echo3': 'cont'}, 'имя достаётся файлу ближе к началу, не быстрейшему')
        self.assertEqual(dict(self.tool('mcp_echo').meta)['mcp.prompts'], {}, 'у сервера без промптов — пусто')
        finished, texts, _ = await self.call('mcp_echo3', text='из Continue')
        self.assertEqual(texts[-1], 'из Continue')
        self.assert_no_warnings(self.kernel)


class NamingTest(McpStandCase):
    """Своё имя и префикс из настроек; конфликт имени, заданного человеком, — ошибка, а не авторазвод."""
    SERVERS = {'ref': server_entry(), 'gh': server_entry('--no-extras'), 'clash': server_entry()}
    SETTINGS_TAIL = ('\n[tools.rename.ref]\necho = "say"\n'
                     '\n[tools.rename.clash]\nadd = "say"\n'
                     '\n[servers.gh]\nprefix = "gh_"\n')
    WAIT_FOR = ('say', 'gh_echo', 'gh_get_weather')

    async def test_rename_prefix_and_person_clash(self):
        def clash_reported():
            return any(n.code == 'mcp_tools.config_error' and "'clash'" in str(n.payload) and "'add'" in str(n.payload)
                       for n in self.notifications(self.kernel))
        # Сервер clash — третий по порядку конфигов и может подняться позже ref и gh (`WAIT_FOR` их не ждёт): ждать
        # его доклада и его тула `echo` явно, не полагаясь на порядок тулов в проходе синхронизации.
        self.assertTrue(await self.wait_for(clash_reported), 'конфликт имени человека доложен')
        await self.wait_tools('echo')
        self.assertFalse(self.kernel.tools.kernel_tool_exists_atomic('mcp_say'), 'имя человека не разводится')
        self.assertEqual(dict(self.tool('echo').meta)['mcp.config'], 'clash', 'сервер clash взял свободное имя echo')
        self.assertEqual(dict(self.tool('say').meta)['mcp.tool'], 'echo')
        finished, texts, _ = await self.call('say', text='hi')
        self.assertEqual(texts[-1], 'hi')


class RequiredTest(McpStandCase):
    """Порог `optional_over`: у сервера больше тулов — опциональные; точечные пометки сильнее порога и файла."""
    OVERRIDES = {('tools', 'optional_over'): 12}
    SERVERS = {'big': server_entry('--many', '10', requiredTools={'add': True}),
               'small': server_entry('--no-extras', required=False)}
    SETTINGS_TAIL = '\n[tools.required.big]\necho = true\n'
    WAIT_FOR = ('echo', 'extra_9', 'mcp_echo')

    async def test_required_cascade(self):
        self.assertTrue(self.tool('echo').required, 'настройка сильнее порога')
        self.assertTrue(self.tool('add').required, 'пометка тула в конфиге сильнее порога')
        self.assertFalse(self.tool('extra_9').required, '20 тулов > 12 — опциональные')
        self.assertEqual(self.tool('extra_9').group, 'reference')
        self.assertFalse(self.tool('mcp_echo').required, 'пометка сервера в конфиге')


class NoiseAndBrokenTest(McpStandCase):
    """Мусор в stdout сервера — предупреждение один раз и работа дальше; битый файл и повтор имени сервера —
    ошибки конфига, остальное живёт."""
    OVERRIDES = {('configs', 'files'): ['mcp.json', 'broken.json', 'missing.json', 'again.json']}
    SERVERS = {'ref': server_entry('--noise')}
    FILES = {'broken.json': '{"mcpServers": {"x": {"args": []}}}',
             'again.json': json.dumps({'mcpServers': {'ref': server_entry()}})}

    async def test_noise_and_broken_configs(self):
        finished, texts, _ = await self.call('echo', text='ok')
        self.assertEqual(texts[-1], 'ok')
        codes = [n.code for n in self.notifications(self.kernel)]
        self.assertEqual(codes.count('mcp_tools.bad_frame'), 1)
        errors = [str(n.payload) for n in self.notifications(self.kernel) if n.code == 'mcp_tools.config_error']
        self.assertEqual(len(errors), 3, errors)
        self.assertTrue(any('command' in text for text in errors), 'stdio без command')
        self.assertTrue(any('missing.json' in text for text in errors))
        self.assertTrue(any('уже описан' in text for text in errors))
        manager = importlib.import_module('modules.mcp_tools.state').MANAGER
        self.assertEqual(manager.order, ('ref',))


class VariablesTest(McpStandCase):
    """Подстановка переменных (вопрос В2): `${env:ИМЯ}` — из окружения хозяина; `${input:id}` без значения — сервер не
    поднимается, запись `[inputs.<id>]` заводится сама; значение задано — сервер поднимается с ним (смена секрета —
событие изменения настроек, ТЗ ядра `TZ_kernel_settings_storage_and_timers` §10 п.5)."""
    WAIT_FOR = ()

    def servers(self):
        return {'ref': server_entry('--delay', '${env:MCP_STAND_DELAY}', '--log', '${input:log_path}')}

    async def asyncSetUp(self):
        import contextlib
        from tests._support import world
        stack = contextlib.ExitStack()
        stack.enter_context(world.env_override('MCP_STAND_DELAY', '0'))
        self.addCleanup(stack.close)
        await super().asyncSetUp()

    async def test_env_and_inputs(self):
        manager = importlib.import_module('modules.mcp_tools.state').MANAGER
        ok = await self.wait_for(lambda: manager.record('ref').state == 'failed', STAND_DEADLINE)
        self.assertTrue(ok)
        self.assertIn('log_path', manager.record('ref').failure)
        self.assertIn('[inputs.log_path]', self.current_text())
        # Значение входа — секрет: окно настроек задаёт его дверью секретного поля; смену секрета ядро называет
        # событием изменения настроек (`changed` — путь, значения в событии нет), модуль поднимает сервер снова. Вписать
        # руками в файл, пока модуль пишет туда состояния, — гонка с редактором (замка он не берёт): путь «вписал
        # руками» проверяют тесты ядра.
        await self.kernel.modules.kernel_set_settings_secret_async('mcp_tools', ('inputs', 'log_path', 'value'),
                                                                   self.log_path())
        await self.wait_tools('echo')
        finished, texts, _ = await self.call('echo', text='с входом')
        self.assertEqual(texts[-1], 'с входом', finished.error_text)
        self.assertTrue(any(m.get('method') == 'tools/call' for m in self.received()), 'лог — по подставленному пути')


class ServersTest(McpStandCase):
    """Свиток «Серверы» (`[servers.<сервер>]`): строку модуль заводит сам — включён, из какого файла, состояние; тумблер
    выключает сервер поверх конфига (тулы снимаются), включает обратно; служебная запись состояния реакций не будит."""

    def text(self):
        return self.current_text()

    async def switch(self, value):
        await self.write_settings_async({('servers', 'ref', 'enabled'): value})

    async def test_rows_status_and_switch(self):
        ok = await self.wait_for(lambda: '[servers.ref]' in self.text() and 'running, tools: ' in self.text())
        self.assertTrue(ok, self.text()[-800:])
        self.assertIn('source = "mcp.json"', self.text())
        await self.switch(False)
        self.assertTrue(await self.wait_for(lambda: not self.kernel.tools.kernel_tool_exists_atomic('echo')),
                        'выключенный сервер — тулы сняты')
        self.assertTrue(await self.wait_for(lambda: 'switched off here' in self.text()))
        await self.switch(True)
        await self.wait_tools('echo')
        finished, texts, _ = await self.call('echo', text='снова')
        self.assertEqual(texts[-1], 'снова')
        self.assertTrue(await self.wait_for(lambda: 'running, tools: ' in self.text()))
        self.assert_no_warnings(self.kernel)
