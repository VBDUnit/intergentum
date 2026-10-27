# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Адаптеры конфигов на образцах всех клиентов (арх §2, «Слой адаптеров конфигов»; ТЗ модуля §5): сниф по
структуре, нормализация полей (синонимы адреса, слова транспорта, включённость, окружение), JSON с комментариями,
пометки обязательности, неизвестные поля, отказы. YAML Continue — дверью YAML ядра."""
import importlib
import json

from tests.stand.mcp_tools._support import McpStandCase


class AdaptersTest(McpStandCase):
    SERVERS = {}
    WAIT_FOR = ()

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.adapters = importlib.import_module('modules.mcp_tools.configs.adapters')
        self.model = importlib.import_module('modules.mcp_tools.configs.model')
        self.jsonc = importlib.import_module('modules.mcp_tools.configs.jsonc')
        self.registry = self.adapters.build_registry(self.kernel.kernel_load_yaml_non_atomic)

    def parse(self, text, filename='mcp.json'):
        adapter, servers = self.adapters.parse_config(self.registry, text, filename, filename)
        return adapter.name, {server.name: server for server in servers}

    async def test_mcp_servers_object_family(self):
        text = json.dumps({'mcpServers': {
            'fs': {'command': 'npx', 'args': ['-y', '@x/fs', 3], 'env': {'N': 1, 'B': True}, 'cwd': '/tmp',
                   'autoApprove': ['read'], 'disabled': True, 'required': False, 'requiredTools': {'read': True}},
            'windsurf': {'serverUrl': 'https://w.example/mcp', 'headers': {'Authorization': 'Bearer t'}},
            'gemini': {'httpUrl': 'https://g.example/stream'},
            'legacy': {'url': 'https://l.example/sse/'},
            'claude_http': {'type': 'http', 'url': 'https://c.example/mcp'},
            'odd': {'command': 'x', 'mystery': 1, 'enabled': False}}})
        name, servers = self.parse(text)
        self.assertEqual(name, 'mcpServers')
        fs = servers['fs']
        self.assertEqual((fs.transport, fs.command, fs.args, fs.cwd), ('stdio', 'npx', ('-y', '@x/fs', '3'), '/tmp'))
        self.assertEqual(fs.env_dict(), {'N': '1', 'B': 'true'})
        self.assertEqual((fs.disabled, fs.required, fs.required_tools), (True, False, (('read', True),)))
        self.assertEqual((fs.extra, fs.unknown), ((('autoApprove', ['read']),), ()), 'поле клиента — без доклада')
        self.assertEqual((servers['windsurf'].transport, servers['windsurf'].url), ('streamable_http',
                                                                                    'https://w.example/mcp'))
        self.assertEqual(servers['windsurf'].headers_dict(), {'Authorization': 'Bearer t'})
        self.assertEqual(servers['gemini'].transport, 'streamable_http')
        self.assertEqual(servers['legacy'].transport, 'sse', 'путь /sse — старый транспорт')
        self.assertEqual(servers['claude_http'].transport, 'streamable_http')
        self.assertEqual((servers['odd'].unknown, servers['odd'].disabled), (('mystery',), True))

    async def test_vscode_zed_continue_codex(self):
        vscode = ('{\n  // comment with "quote"\n  "inputs": [],\n  "servers": {\n    "gh": {"type": "sse", '
                  '"url": "http://h//x/events"},\n    "loc": {"type": "stdio", "command": "uvx", "args": ["m",],},\n'
                  '  },\n}\n')
        name, servers = self.parse(vscode)
        self.assertEqual(name, 'vscode')
        self.assertEqual((servers['gh'].transport, servers['gh'].url), ('sse', 'http://h//x/events'),
                         '// внутри строки — не комментарий')
        self.assertEqual(servers['loc'].args, ('m',), 'висячие запятые')
        name, servers = self.parse(json.dumps({'editor': 1, 'mcp': {'servers': {'s': {'command': 'c'}}}}),
                                   'settings.json')
        self.assertEqual((name, list(servers)), ('vscode', ['s']), 'settings.json VS Code: mcp.servers')
        zed = json.dumps({'context_servers': {
            'old': {'command': {'path': '/bin/z', 'args': ['a'], 'env': {'K': 'v'}}, 'settings': {}},
            'new': {'source': 'custom', 'command': 'z2', 'args': ['b']}, 'remote': {'url': 'https://z/mcp'}}})
        name, servers = self.parse(zed, 'settings.json')
        self.assertEqual(name, 'zed')
        self.assertEqual((servers['old'].command, servers['old'].args, servers['old'].env_dict()),
                         ('/bin/z', ('a',), {'K': 'v'}))
        self.assertEqual((servers['new'].command, servers['remote'].transport), ('z2', 'streamable_http'))
        cont = json.dumps({'mcpServers': [{'name': 'a', 'command': 'x'}, {'name': 'b', 'type': 'sse', 'url': 'http://b'}]})
        name, servers = self.parse(cont, 'config.json')
        self.assertEqual((name, list(servers), servers['b'].transport), ('continue', ['a', 'b'], 'sse'))
        old = json.dumps({'experimental': {'modelContextProtocolServers': [
            {'transport': {'type': 'stdio', 'command': 'x', 'args': ['1']}}]}})
        name, servers = self.parse(old, 'config.json')
        self.assertEqual((name, list(servers), servers['server1'].args), ('continue', ['server1'], ('1',)))
        codex = ('model = "o3"\n[mcp_servers.docs]\ncommand = "docs"\nargs = ["-p"]\nenv = { "A" = "1" }\n'
                 'startup_timeout_sec = 20\n[mcp_servers.web]\nurl = "https://web/mcp"\n'
                 'http_headers = { "X-Key" = "k" }\nenabled = false\n')
        name, servers = self.parse(codex, 'config.toml')
        self.assertEqual(name, 'codex')
        self.assertEqual((servers['docs'].args, servers['docs'].env_dict(), servers['docs'].unknown),
                         (('-p',), {'A': '1'}, ()))
        self.assertEqual((servers['web'].headers_dict(), servers['web'].disabled), ({'X-Key': 'k'}, True))

    async def test_continue_yaml_through_the_kernel_door(self):
        text = ('name: My blocks\nversion: 0.0.1\nschema: v1\nmcpServers:\n  - name: SQLite\n    command: npx\n'
                '    args: ["-y", "mcp-sqlite", "/tmp/db.sqlite"]\n    env:\n      PORT: 8080\n'
                '  - name: Remote\n    type: streamable-http\n    url: https://r.example/mcp\n')
        name, servers = self.parse(text, 'sqlite.yaml')
        self.assertEqual(name, 'continue_yaml')
        self.assertEqual((servers['SQLite'].args[-1], servers['SQLite'].env_dict()), ('/tmp/db.sqlite', {'PORT': '8080'}))
        self.assertEqual(servers['Remote'].transport, 'streamable_http')
        with self.assertRaises(self.model.ConfigError):
            self.parse('mcpServers: [a, b\n', 'broken.yaml')

    async def test_refusals(self):
        cases = (
            ('{"mcpServers": {"x": {"command": "a", "url": "https://b"}}}', 'и command, и адрес'),
            ('{"mcpServers": {"x": {"url": "ftp://b"}}}', 'http://'),
            ('{"mcpServers": {"x": {"type": "carrier-pigeon", "command": "a"}}}', 'неизвестен'),
            ('{"mcpServers": {"x": {"url": "https://a", "serverUrl": "https://b"}}}', 'дважды'),
            ('{"mcpServers": {"x": {"command": "a", "args": "-y"}}}', 'список строк'),
            ('{"mcpServers": {"x": {"command": "a", "disabled": "yes"}}}', 'true или false'),
            ('{"mcpServers": {"x": {"command": "  "}}}', 'command пуст'),
            ('{"servers": {"x": {"command": "a"}}, "mcpServers": {}}', None),
            ('{"other": 1}', 'не узнан'),
            ('not json at all', 'не узнан'),
            ('{"mcpServers": [{"name": "a", "command": "x"}, {"name": "a", "command": "y"}]}', 'повторяется'),
        )
        for text, fragment in cases:
            with self.subTest(text=text):
                if fragment is None:
                    self.assertEqual(self.parse(text)[0], 'vscode', 'специфичный сниф раньше общего')
                    continue
                with self.assertRaises(self.model.ConfigError) as caught:
                    self.parse(text)
                self.assertIn(fragment, str(caught.exception))
        self.assertEqual(self.jsonc.loads('{"a": "/* not */", /* yes */ "b": [1,],}'), {'a': '/* not */', 'b': [1]})

    async def test_same_launch(self):
        _, servers = self.parse(json.dumps({'mcpServers': {'a': {'command': 'x', 'args': ['1'], 'required': True},
                                                           'b': {'command': 'x', 'args': ['1']},
                                                           'c': {'command': 'x', 'args': ['2']}}}))
        self.assertTrue(servers['a'].same_launch(servers['b']), 'пометки не меняют способ подключения')
        self.assertFalse(servers['a'].same_launch(servers['c']))


class WindowsCommandTest(McpStandCase):
    """Поиск команды на Windows (`transports/command.py`): `npx` → `npx.cmd` по `PATH` и `PATHEXT`; с путём или
    расширением — как есть; не нашлось — как есть."""
    SERVERS = {}
    WAIT_FOR = ()

    async def test_resolve(self):
        resolve = importlib.import_module('modules.mcp_tools.transports.command').resolve
        files = {'C:\\Program Files\\nodejs\\npx.cmd', 'C:\\Tools\\uvx.exe', 'C:\\Tools\\npx.cmd'}
        path = 'C:\\Windows;"C:\\Program Files\\nodejs";;C:\\Tools'
        self.assertEqual(resolve('npx', path, '.COM;.EXE;.BAT;.CMD', files.__contains__),
                         'C:\\Program Files\\nodejs\\npx.cmd', 'первый каталог PATH, где нашлось')
        self.assertEqual(resolve('uvx', path, None, files.__contains__), 'C:\\Tools\\uvx.exe', 'PATHEXT по умолчанию')
        for command in ('npx.cmd', 'C:\\x\\npx', 'nosuch', ''):
            with self.subTest(command=command):
                self.assertEqual(resolve(command, path, None, files.__contains__), command)
