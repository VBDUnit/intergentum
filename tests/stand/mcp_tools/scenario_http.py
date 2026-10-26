# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сетевые транспорты модуля `mcp_tools` (ТЗ модуля М2): Streamable HTTP (ответ JSON и поток SSE, сессия, заголовок
версии, поток GET с возобновлением, истечение сессии и новое рукопожатие, `DELETE` при остановке) и старый HTTP+SSE
на эталонном HTTP-сервере (`fixtures/http_server.py`); токен из секретного поля настроек — заголовком, файл без него.

Файл не называется `test_*`: его запускает отдельным интерпретатором обёртка `test_http_stand.py` — стенду нужен
модуль `net`, а копия пакета модуля в процессе тестов одна (её занял стенд `net`).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import json
import os
import subprocess
import sys
import unittest

from tests.stand.mcp_tools import _support
from tests.stand.mcp_tools._support import FIXTURES, STAND_DEADLINE, McpStandCase, module_dir

_support.COMPANIONS.append('net')
HTTP_SERVER = os.path.join(FIXTURES, 'http_server.py')
TOKEN = 'stand-secret-token'


class HttpStandCase(McpStandCase):
    #: Ключи эталонного HTTP-сервера класса и путь до точки (`/mcp` или `/sse`).
    FLAGS = ()
    PATH = '/mcp'
    TRANSPORT = 'http'

    async def asyncSetUp(self):
        import tempfile
        self.http_log = os.path.join(tempfile.mkdtemp(prefix='fmaos-mcp-http-'), 'http.jsonl')
        self.server_process = subprocess.Popen([sys.executable, HTTP_SERVER, '--log', self.http_log, *self.FLAGS],
                                               stdout=subprocess.PIPE, text=True)
        self.addCleanup(self._stop_server)
        line = self.server_process.stdout.readline()
        self.port = int(line.split()[1])
        await super().asyncSetUp()

    def _stop_server(self):
        self.server_process.kill()
        self.server_process.wait(10)
        self.server_process.stdout.close()

    def servers(self):
        return {'web': {'type': self.TRANSPORT, 'url': f'http://127.0.0.1:{self.port}{self.PATH}'}}

    def http(self):
        if not os.path.exists(self.http_log):
            return []
        with open(self.http_log, encoding='utf-8') as stream:
            return [json.loads(line) for line in stream if line.strip()]

    def bodies(self, method):
        out = []
        for entry in self.http():
            body = entry['body']
            for message in (body if isinstance(body, list) else [body] if body else []):
                if message.get('method') == method:
                    out.append((entry, message))
        return out


class StreamableJsonTest(HttpStandCase):
    async def test_session_version_and_json_answers(self):
        finished, texts, _ = await self.call('echo', text='по сети')
        self.assertEqual((finished.outcome, texts[-1]), ('result', 'по сети'))
        _, texts, _ = await self.call('add', a='2', b='3')
        self.assertEqual(texts[-1], '5')
        (init_entry, init), = self.bodies('initialize')
        self.assertIsNone(init_entry['session'], 'рукопожатие — без сессии')
        calls = self.bodies('tools/call')
        session = calls[0][0]['session']
        self.assertTrue(session, 'после рукопожатия — заголовок сессии')
        self.assertEqual({entry['session'] for entry, _ in calls}, {session})
        self.assertEqual(calls[0][0]['version'], init['params']['protocolVersion'], 'заголовок версии')
        ok = await self.wait_for(lambda: any(e['method'] == 'GET' and e['session'] == session for e in self.http()))
        self.assertTrue(ok, 'поток GET для сообщений сервера открыт')
        self.assertIn(self.tool('echo').group, ('reference-http',))
        await self.kernel.kernel_shutdown_async(0)
        self.assertTrue(any(e['method'] == 'DELETE' and e['session'] == session for e in self.http()),
                        'остановка закрывает сессию')
        self.assert_no_warnings(self.kernel)


class StreamableSseTest(HttpStandCase):
    FLAGS = ('--sse', '--no-get')

    async def test_sse_answers_and_server_requests(self):
        finished, texts, _ = await self.call('echo', text='потоком')
        self.assertEqual(texts[-1], 'потоком', 'ответ пришёл событием потока SSE')
        _, texts, _ = await self.call('ask_client')
        self.assertEqual(json.loads(texts[-1]), {}, 'запрос сервера в потоке — ответ клиента отдельным POST')
        self.assert_no_warnings(self.kernel)


class SessionExpiryTest(HttpStandCase):
    FLAGS = ('--expire-after', '3', '--no-get')

    async def test_expired_session_is_an_error_and_the_next_call_starts_a_new_one(self):
        first, _, _ = await self.call('echo', text='1')
        self.assertEqual(first.outcome, 'result')
        expired, _, _ = await self.call('echo', text='2')
        self.assertEqual((expired.outcome, expired.error_code), ('error', 'mcp_tools.server_down'))
        self.assertIn('404', expired.error_text)
        again, texts, _ = await self.call('echo', text='3')
        self.assertEqual((again.outcome, texts[-1]), ('result', '3'), 'новое рукопожатие')
        self.assertEqual(len(self.bodies('initialize')), 2)


class TokenTest(HttpStandCase):
    FLAGS = ('--token', TOKEN, '--no-get')
    SETTINGS_TAIL = f'\n[auth.web]\ntoken = "{TOKEN}"\n'

    async def test_token_from_a_secret_field(self):
        finished, texts, _ = await self.call('echo', text='с токеном')
        self.assertEqual(texts[-1], 'с токеном')
        self.assertTrue(all(e['authorization'] == f'Bearer {TOKEN}' for e in self.http()))
        with open(os.path.join(module_dir(), 'settings.toml'), encoding='utf-8') as stream:
            self.assertNotIn(TOKEN, stream.read(), 'вписанный руками токен ядро убрало из файла')


class NoTokenTest(HttpStandCase):
    FLAGS = ('--token', TOKEN)
    WAIT_FOR = ()

    async def test_unauthorized_server_fails_to_start_honestly(self):
        manager = importlib.import_module('modules.mcp_tools.state').MANAGER
        ok = await self.wait_for(lambda: manager.record('web').state == 'failed', STAND_DEADLINE)
        self.assertTrue(ok)
        self.assertIn('401', manager.record('web').failure)


class LegacySseTest(HttpStandCase):
    FLAGS = ('--mode', 'legacy')
    PATH = '/sse'
    TRANSPORT = 'sse'

    async def test_legacy_transport(self):
        finished, texts, _ = await self.call('echo', text='старый')
        self.assertEqual((finished.outcome, texts[-1]), ('result', 'старый'))
        _, texts, _ = await self.call('ask_client')
        self.assertEqual(json.loads(texts[-1]), {})
        posts = [e for e in self.http() if e['method'] == 'POST']
        self.assertTrue(posts and all(e['path'].startswith('/messages?session=') for e in posts),
                        'сообщения — на адрес из события endpoint')
        self.assert_no_warnings(self.kernel)


if __name__ == '__main__':
    unittest.main()
