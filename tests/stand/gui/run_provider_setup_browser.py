# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ручная сквозная приёмка с Chromium. Запуск из корня: python -m tests.stand.gui.run_provider_setup_browser."""
import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from tests.stand.gui import _support, test_settings_window_stand as gui
from tests.stand.inference._http_stub import HttpStub
from tests.stand.inference.test_model_selection_stand import loaded, models
from tests.stand.gui.test_provider_connections_stand import responses

ROOT = Path(__file__).resolve().parents[3]


class BrowserSetup(gui.ProviderSetupTest):
    async def runTest(self):
        loop = asyncio.get_running_loop()
        completed = loop.create_future()

        gate = asyncio.Lock()

        async def command(name, args):
            if name == 'finish':
                completed.set_result(args['result'])
                return {}
            # The GUI stand owns one request cursor. Keep dispatch and matching its reply together.
            async with gate:
                if name == 'default_provider_status':
                    return {'status': 'done', 'value': await self.done(name)}
                self.assertIn(name, ('read_settings', 'write_settings', 'write_secret_setting', 'create_agent'))
                return await self.result_of(name, **args)

        class Handler(SimpleHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                if self.path.split('?')[0] != '/test':
                    return super().do_GET()
                page = (ROOT / 'tests/frontend/provider-setup-browser.html').read_bytes()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(page)

            def do_POST(self):
                if self.path != '/command':
                    return self.send_error(404)
                if self.headers.get('Origin') != f'http://127.0.0.1:{self.server.server_port}':
                    return self.send_error(403)
                length = int(self.headers.get('Content-Length', 0))
                if not 0 < length <= 1024 * 1024:
                    return self.send_error(413)
                data = json.loads(self.rfile.read(length))
                try:
                    result = asyncio.run_coroutine_threadsafe(command(data['command'], data['args']), loop).result(25)
                except Exception:
                    return self.send_error(500)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(result).encode())

        handler = partial(Handler, directory=ROOT / 'modules/gui/frontend')
        with ThreadingHTTPServer(('127.0.0.1', 0), handler) as server, tempfile.TemporaryDirectory() as profile:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                url = f'http://127.0.0.1:{server.server_port}/test?{self.order}'
                if self.order == 'empty':
                    url += '&server=' + self.stub.base_url
                flags = ['--headless', '--disable-gpu', '--disable-dev-shm-usage', '--no-sandbox',
                         '--no-first-run', '--disable-background-networking', '--no-proxy-server']
                with subprocess.Popen([self.browser, *flags, '--user-data-dir=' + profile, url],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as browser:
                    try:
                        self.assertEqual(await asyncio.wait_for(completed, 90), 'ok')
                        for _ in range(250):
                            if any(r[0] == 'POST' for r in self.stub.requests):
                                break
                            await asyncio.sleep(.04)
                        requests = [r for r in self.stub.requests if r[0] == 'POST']
                        self.assertTrue(requests, 'agent did not contact the selected server')
                        _, path, headers, body = requests[0]
                        self.assertEqual(path, '/v1/chat/completions')
                        auth = {k.lower(): v for k, v in headers.items()}.get('authorization')
                        if self.order == 'empty':
                            self.assertEqual(json.loads(body)['model'], 'loaded-local-instance')
                            self.assertIsNone(auth)
                        else:
                            self.assertEqual(json.loads(body)['model'], 'deepseek-chat')
                            self.assertEqual(auth, 'Bearer loopback-test-only')
                    finally:
                        browser.terminate()
            finally:
                await asyncio.to_thread(server.shutdown)
                thread.join()


def main():
    browser = shutil.which('chromium') or shutil.which('google-chrome')
    if not browser:
        raise SystemExit('Chromium is required')
    stock = (ROOT / 'modules/inference/settings.toml').read_text(encoding='utf-8')
    for order in ('selection-first', 'key-first', 'empty'):
        stub = HttpStub()
        try:
            responses(stub, 'OPENAI_CHAT', 'deepseek-chat', '/v1', '/v1/chat/completions', '')
            if order == 'empty':
                stub.on('/api/v1/models', models({'models': [loaded('on-disk'),
                                                            loaded('local-model', 'loaded-local-instance')]}))
            settings = stock
            if order != 'empty':
                settings += f'\n[providers.openrouter]\nfamily = "OPENAI_CHAT"\ndialect = "deepseek"\n'
                settings += f'placement = "cloud"\nbase_url = "{stub.base_url}"\ndefault_model = "deepseek-chat"\n'
                settings += '[providers.strata]\nenabled = false\n'
            with patch.dict(os.environ, {'NO_PROXY': '*', 'no_proxy': '*'}):
                # The stand caches a module folder per process. Each launch gets its own test connection.
                case = BrowserSetup('runTest')
                case.order, case.stub, case.browser = order, stub, browser
                folder = Path(_support.module_set(with_inference=True)) / 'inference/settings.toml'
                folder.write_text(settings, encoding='utf-8')
                result = unittest.TextTestRunner().run(case)
                if not result.wasSuccessful():
                    return 1
        finally:
            stub.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
