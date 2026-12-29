# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Внешние MCP-клиенты на stdlib. Оснастка — не образец."""

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection, HTTPSConnection
import json
from pathlib import Path
from queue import Empty, Queue
import shutil
import socket
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
import unittest

from tests.stand.net._support import TLS_CERT, TLS_KEY, free_port


ROOT = Path(__file__).resolve().parents[3]
FIXTURE = Path(__file__).parent / 'fixtures/mcp_host'
CORE = ('bootstrap', 'files', 'roles', 'recognizer', 'forwarding', 'basic_tools', 'mcp_server', 'net', 'images')
VERSION = '2025-11-25'
INIT = {'protocolVersion': VERSION, 'capabilities': {}, 'clientInfo': {'name': 'test', 'version': '1'}}
PNG = ('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+j9mQAAAAASUVORK5CYII=')
ECHO_RIGHT = """- tool: mcp_echo_attachment
  arguments:
    picture:
      constraint: |
        assert: const.true
"""
RELOAD_RIGHT = '- tool: mcp_reload\n'
FILE_RIGHT = """- tool: read_binary_file
  arguments:
    path:
      constraint: |
        assert: const.true
"""
HOLD_RIGHT = """- tool: mcp_hold
  arguments:
    marker:
      constraint: |
        assert: const.true
"""
LAUNCH_RIGHT = """- tool: launch_mcp_server
  arguments:
    transport:
      constraint: |
        assert: const.true
    tools:
      constraint: |
        assert: const.true
    port:
      constraint: |
        assert: const.true
    bind:
      constraint: |
        assert: const.true
    resources:
      constraint: |
        assert: const.true
"""


def envelope(method, identifier=None, params=None):
    value = {'jsonrpc': '2.0', 'method': method, 'params': params or {}}
    if identifier is not None:
        value['id'] = identifier
    return json.dumps(value).encode('ascii')


def hold_right(*allowed):
    return HOLD_RIGHT.replace('assert: const.true', 'assert: str.value_in\n        values: ' + json.dumps(allowed))


@contextmanager
def instance(root, *, server_settings='', **args):
    with TemporaryDirectory(prefix='intergentum-mcp-server-') as temporary:
        folder = Path(temporary)
        settings = folder / 'settings'
        modules = folder / 'modules'
        for name in CORE:
            shutil.copytree(ROOT / 'modules' / name, modules / name, ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(FIXTURE, modules / 'mcp_host')

        def put(relative, text):
            path = settings / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')

        put('modules/bootstrap/settings.toml', '[root]\nkind = "tool"\nname = ' + json.dumps(root)
            + '\n[root.args]\n' + ''.join(f'{key} = {json.dumps(value)}\n' for key, value in args.items()))
        work = folder / 'work'
        work.mkdir()
        (work / 'image.png').write_bytes(base64.b64decode(PNG))
        put('modules/files/settings.toml', f'[working_dir]\noverride = {json.dumps(str(work))}\n')
        put('kernel/settings.toml', f'block_swap_dir = {json.dumps(str(folder / "swap"))}\nkernel_language = "en"\n'
            f'protected_settings_key_path = {json.dumps(str(folder / "local.bin"))}\n')
        if server_settings:
            put('modules/mcp_server/settings.toml', server_settings)
        with (folder / 'stderr').open('w+b') as stderr:
            with subprocess.Popen(
                (sys.executable, '-m', 'launch.main', f'--modules={modules}', f'--settings_dir={settings}'),
                cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
            ) as process:
                lines = Queue()

                def read_stdout():
                    for line in process.stdout:
                        lines.put(line)

                reader = Thread(target=read_stdout, daemon=True)
                reader.start()
                try:
                    yield process, lines
                except BaseException:
                    stderr.seek(0)
                    print(stderr.read().decode('utf-8', errors='replace'), file=sys.stderr)
                    raise
                finally:
                    process.stdin.close()
                    try:
                        process.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                    reader.join(timeout=2)


def post(port, method, identifier=None, params=None, *, session=None, origin=None, token=None, tls=None, chunked=False):
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json, text/event-stream'}
    if session:
        headers.update({'Mcp-Session-Id': session, 'MCP-Protocol-Version': VERSION})
    if origin:
        headers['Origin'] = origin
    if token:
        headers['Authorization'] = 'Bearer ' + token
    connection = (HTTPSConnection('localhost', port, timeout=8, context=tls) if tls
                  else HTTPConnection('127.0.0.1', port, timeout=8))
    try:
        data = envelope(method, identifier, params)
        body = (data[:5], data[5:]) if chunked else data
        connection.request('POST', '/mcp', body, headers, encode_chunked=chunked)
        reply = connection.getresponse()
        data = reply.read()
        return reply.status, reply.getheader('Mcp-Session-Id'), json.loads(data) if data else None
    finally:
        connection.close()


def wait_http(process, send):
    deadline = monotonic() + 15
    while True:
        try:
            return send('initialize', 1, INIT)
        except ConnectionRefusedError:
            if process.poll() is not None or monotonic() >= deadline:
                raise
            sleep(0.05)


def seen(lines, expected, *, anywhere=False):
    deadline = monotonic() + 8
    while True:
        line = lines.get(timeout=max(0, deadline - monotonic())).strip()
        if expected == line or (anywhere and expected in line):
            return
        if monotonic() >= deadline:
            raise AssertionError(f'{expected!r} not received, last line {line!r}')


def command(process, lines, text):
    process.stdin.write(text + b'\n')
    process.stdin.flush()
    seen(lines, b'ack:' + text)


class ExternalMcp(unittest.TestCase):
    def check_attachment(self, response):
        result = response['result']
        self.assertFalse(result.get('isError', False), result)
        text, image = result['content']
        self.assertEqual(text, {'type': 'text', 'text': 'received'})
        self.assertEqual(image['type'], 'image')
        self.assertEqual(base64.b64decode(image['data']), base64.b64decode(PNG))

    def assert_not_seen(self, lines, marker):
        while True:
            try:
                self.assertNotEqual(lines.get(timeout=0.2).strip(), marker)
            except Empty:
                return

    def test_stdio_root_has_strong_rights_and_native_attachments(self):
        resources = '"fixture://image": {path: image.png}\n"fixture://hello": Hello\n'
        with instance('launch_mcp_server', transport='stdio', tools=ECHO_RIGHT + RELOAD_RIGHT + FILE_RIGHT,
                      prompts='guide: Test guide', resources=resources,
                      server_settings='[limits]\nmax_request_bytes = 4096\n') as (process, lines):
            def send(method, identifier=None, params=None, *, expect_id=True):
                process.stdin.write(envelope(method, identifier, params) + b'\n')
                process.stdin.flush()
                if identifier is not None:
                    response = json.loads(lines.get(timeout=15))
                    self.assertEqual(response['id'], identifier if expect_id else None)
                    return response
                return None

            initialization = send('initialize', 1, INIT)['result']
            self.assertEqual(initialization['protocolVersion'], VERSION)
            self.assertEqual(initialization['capabilities'], {'tools': {}, 'prompts': {}, 'resources': {}})
            send('notifications/initialized')
            exported = send('tools/list', 2)['result']['tools']
            self.assertEqual(exported[0]['description'], 'Echo. Return a picture.')
            self.assertEqual(exported[0]['inputSchema']['properties']['picture']['description'], 'Picture. Use base64.')
            self.assertEqual([tool['name'] for tool in exported],
                             ['mcp_echo_attachment', 'mcp_reload', 'read_binary_file'])
            self.assertIn('error', send('tools/call', 3, {'name': 'list_descendants'}))
            echo = {'name': 'mcp_echo_attachment', 'arguments': {'picture': PNG}}
            self.check_attachment(send('tools/call', 4, echo))
            self.assertIn('snapshot loading', send('tools/call', 5, {'name': 'mcp_reload'})['error']['message'])
            self.check_attachment(send('tools/call', 6, echo))
            other = base64.b64encode(b'other bytes').decode('ascii')
            packed = send('tools/call', 14, {'name': 'mcp_echo_attachment',
                                            'arguments': {'picture': [PNG, other, PNG]}})
            text, first, second, third = packed['result']['content']
            self.assertEqual(text['text'], 'received')
            self.assertEqual((first['data'], second['resource']['blob'], third['data']), (PNG, other, PNG))
            self.assertTrue(second['resource']['uri'].startswith('intergentum://attachment/chunk_'))
            self.assertEqual(send('prompts/list', 7)['result']['prompts'], [{'name': 'guide'}])
            messages = send('prompts/get', 8, {'name': 'guide'})['result']['messages']
            self.assertEqual(messages[0]['content']['text'], 'Test guide')
            listed = send('resources/list', 9)['result']['resources']
            self.assertEqual([entry['uri'] for entry in listed], ['fixture://image', 'fixture://hello'])
            image = send('resources/read', 10, {'uri': 'fixture://image'})['result']['contents'][0]
            self.assertEqual(image['blob'], PNG)
            self.assertEqual(image['mimeType'], 'image/png')
            hello = send('resources/read', 11, {'uri': 'fixture://hello'})['result']['contents'][0]
            self.assertEqual(hello['text'], 'Hello')
            invalid = {'name': 'mcp_echo_attachment', 'arguments': {'picture': 'not Base64'}}
            self.assertIn('error', send('tools/call', 12, invalid))
            large = {'name': 'mcp_echo_attachment', 'arguments': {'picture': 'A' * 4096}}
            self.assertIn('configured limit', send('tools/call', 13, large, expect_id=False)['error']['message'])
            process.stdin.close()
            self.assertEqual(process.wait(timeout=8), 0)

    def test_http_child_uses_weak_rights_and_independent_sessions(self):
        port = free_port()
        common = ('first-started', 'second-started', 'replayed', 'pause-before-body', 'starting-before-snapshot')
        inherited = LAUNCH_RIGHT + ECHO_RIGHT + hold_right(*common, 'ancestor-only')
        exported = LAUNCH_RIGHT + ECHO_RIGHT + hold_right(*common, 'server-only')
        with instance('mcp_test_host', port=str(port), rights=inherited, export=exported) as (process, lines):
            def send(*args, **kwargs):
                return post(port, *args, **kwargs)

            status, first, response = wait_http(process, send)
            self.assertEqual(status, 200)
            self.assertEqual(response['result']['protocolVersion'], VERSION)
            self.assertEqual(send('initialize', 1, INIT, origin='http://unrelated.invalid')[0], 403)
            _, second, _ = send('initialize', 1, INIT)
            self.assertNotEqual(first, second)
            for session in (first, second):
                self.assertEqual(send('notifications/initialized', session=session)[0], 202)
                _, _, catalog = send('tools/list', 2, session=session)
                self.assertEqual([tool['name'] for tool in catalog['result']['tools']], ['mcp_echo_attachment', 'mcp_hold'])
            echo = {'name': 'mcp_echo_attachment', 'arguments': {'picture': PNG}}
            for marker in ('ancestor-only', 'server-only'):
                refusal = send('tools/call', 10, {'name': 'mcp_hold', 'arguments': {'marker': marker}}, session=first)[2]
                self.assertTrue(refusal['result']['isError'])
                self.assert_not_seen(lines, marker)
            with ThreadPoolExecutor(max_workers=2) as clients:
                pending = clients.submit(send, 'tools/call', 3,
                    {'name': 'mcp_hold', 'arguments': {'marker': 'first-started'}}, session=first)
                seen(lines, b'first-started')
                self.check_attachment(send('tools/call', 3, echo, session=second, chunked=True)[2])
                self.assertEqual(send('notifications/cancelled', params={'requestId': 3}, session=first)[0], 202)
                self.assertEqual(pending.result()[0], 202)

                pending = clients.submit(send, 'tools/call', 4,
                    {'name': 'mcp_hold', 'arguments': {'marker': 'second-started'}}, session=second)
                seen(lines, b'second-started')
                command(process, lines, b'pause')
                self.assertIn('World paused', pending.result()[2]['result']['content'][0]['text'])
                paused = send('tools/call', 5,
                    {'name': 'mcp_hold', 'arguments': {'marker': 'replayed'}}, session=first)[2]
                self.assertTrue(paused['result']['isError'])
                command(process, lines, b'resume')
                self.check_attachment(send('tools/call', 6, echo, session=first)[2])
                self.assert_not_seen(lines, b'replayed')

                pre_start = send('tools/call', 8,
                    {'name': 'mcp_hold', 'arguments': {'marker': 'pause-before-body'}}, session=first)[2]
                self.assertIn('World paused', pre_start['result']['content'][0]['text'])
                command(process, lines, b'resume')
                self.check_attachment(send('tools/call', 9, echo, session=first)[2])
                self.assert_not_seen(lines, b'pause-before-body')

                pending = clients.submit(send, 'tools/call', 7,
                    {'name': 'mcp_hold', 'arguments': {'marker': 'starting-before-snapshot'}}, session=first)
                seen(lines, b'starting-before-snapshot')
                command(process, lines, b'snapshot')
                status, third, _ = wait_http(process, send)
                self.assertEqual(status, 200)
                self.assertNotIn(third, (first, second))
                self.assertEqual(send('tools/list', 2, session=first)[0], 404)
                self.assertEqual(send('notifications/initialized', session=third)[0], 202)
                self.check_attachment(send('tools/call', 7, echo, session=third)[2])
                try:
                    status, _, result = pending.result()
                    if status == 200:
                        self.assertTrue('error' in result or result['result'].get('isError'), result)
                except ConnectionError:
                    pass
                self.assert_not_seen(lines, b'starting-before-snapshot')

                command(process, lines, b'deny')
                catalog = send('tools/list', 11, session=third)[2]['result']['tools']
                self.assertEqual([tool['name'] for tool in catalog], ['mcp_echo_attachment'])
                command(process, lines, b'revoke')
                self.assertEqual(send('tools/list', 12, session=third)[2]['result']['tools'], [])
                self.assertIn('error', send('tools/call', 13, echo, session=third)[2])

    def test_https_token_and_weak_right_without_backing(self):
        port = free_port()
        tls = ssl.create_default_context(cafile=TLS_CERT)
        token = 'mcp-test-token'
        settings = ('[server]\n' + f'tls_cert = {json.dumps(TLS_CERT)}\ntls_key = {json.dumps(TLS_KEY)}\n'
                    f'token = {json.dumps(token)}\n')
        with instance('mcp_test_host', port=str(port), rights=LAUNCH_RIGHT, export=ECHO_RIGHT + FILE_RIGHT,
                      bind='0.0.0.0', resources='"fixture://image": {path: image.png}',
                      server_settings=settings) as (process, _lines):
            def send(*args, **kwargs):
                return post(port, *args, **kwargs, tls=tls)

            self.assertEqual(wait_http(process, send)[0], 401)
            self.assertEqual(send('initialize', 1, INIT, token='wrong')[0], 401)
            status, session, _ = send('initialize', 1, INIT, token=token)
            self.assertEqual(status, 200)
            self.assertEqual(send('notifications/initialized', session=session, token=token)[0], 202)
            catalog = send('tools/list', 2, session=session, token=token)[2]
            self.assertEqual(catalog['result']['tools'], [])
            self.assertIn('error', send('tools/call', 3, {'name': 'mcp_echo_attachment'}, session=session, token=token)[2])
            self.assertIn('error', send('resources/read', 4, {'uri': 'fixture://image'}, session=session, token=token)[2])
        with socket.socket() as address:
            address.bind(('0.0.0.0', port))

    def test_plain_http_outside_loopback_is_refused(self):
        port = free_port()
        with instance('launch_mcp_server', transport='shttp', tools='[]', bind='0.0.0.0',
                      port=str(port)) as (process, lines):
            seen(lines, b'Listening outside loopback requires HTTPS and a bearer token')
            self.assertEqual(process.wait(timeout=8), 0)
        with socket.socket() as address:
            address.bind(('0.0.0.0', port))

    def test_tls_bad_pair_fails_before_binding(self):
        port = free_port()
        settings = '[server]\n' + f'tls_cert = {json.dumps(TLS_CERT)}\ntls_key = {json.dumps(TLS_CERT)}\n'
        with instance('launch_mcp_server', transport='shttp', tools='[]', port=str(port),
                      server_settings=settings) as (_process, lines):
            seen(lines, 'пара TLS не поднялась'.encode('utf-8'), anywhere=True)
        with socket.socket() as address:
            address.bind(('127.0.0.1', port))
