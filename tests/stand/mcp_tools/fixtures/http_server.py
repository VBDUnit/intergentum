# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эталонный сервер MCP по HTTP для стенда модуля `mcp_tools` — отдельный процесс на stdlib, без системы.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**

Первая строка stdout — порт (`PORT 12345`). Режимы: `--mode streamable` (по умолчанию) — Streamable HTTP на `/mcp`;
`--mode legacy` — HTTP+SSE: поток `GET /sse`, сообщения — `POST /messages?session=…`. Ключи: `--sse` — отвечать на
`tools/call` потоком SSE (с уведомлением о прогрессе перед ответом); `--token Т` — требовать `Authorization: Bearer Т`;
`--no-get` — `405` на `GET /mcp`; `--expire-after N` — после N запросов сессия истекает (`404`); `--log ПУТЬ` —
журнал запросов строками JSON (метод, путь, заголовки сессии, версии и авторизации, тело); `--oauth` — сервер MCP
требует токен OAuth и сам же служит сервером авторизации на `/as` (метаданные RFC 9728 и RFC 8414, регистрация
RFC 7591, вход с PKCE S256 — `GET /as/authorize` сразу возвращает браузер с кодом, обмен и обновление на
`/as/token`); `--token-uses N` — выданный токен годен на N запросов (затем `401` — обновление).
"""
import argparse
import base64
import hashlib
import http.server
import json
import queue
import sys
import threading
import time
import urllib.parse
import uuid

TOOLS = [
    {'name': 'echo', 'description': 'Echo the text back.',
     'inputSchema': {'type': 'object', 'properties': {'text': {'type': 'string'}}, 'required': ['text']}},
    {'name': 'add', 'description': 'Add two integers.',
     'inputSchema': {'type': 'object', 'properties': {'a': {'type': 'integer'}, 'b': {'type': 'integer'}},
                     'required': ['a', 'b']}},
    {'name': 'ask_client', 'description': 'Ping the client over the stream.', 'inputSchema': {'type': 'object'}},
]


class State:
    def __init__(self, options):
        self.options = options
        self.lock = threading.Lock()
        self.sessions = {}
        self.requests = 0
        self.log = open(options.log, 'a', encoding='utf-8') if options.log else None
        self.pending = {}                    # id запроса сервера → [событие, ответ]
        self.streams = {}                    # сессия → очередь сообщений потока GET / потока legacy
        self.next_id = 0
        self.access = {}                     # токен доступа → сколько запросов ещё годен
        self.refresh = set()
        self.clients = set()
        self.codes = {}                      # код → (клиент, вызов PKCE, адрес возврата, ресурс)

    def record(self, entry):
        if self.log is not None:
            with self.lock:
                self.log.write(json.dumps(entry) + '\n')
                self.log.flush()


def call_tool(state, name, args, push):
    """Результат тула; `push(сообщение)` — отправить сообщение серверу по текущему потоку (запрос клиенту)."""
    if name == 'echo':
        return {'content': [{'type': 'text', 'text': args.get('text', '')}]}
    if name == 'add':
        return {'content': [{'type': 'text', 'text': str(args['a'] + args['b'])}]}
    if name == 'ask_client':
        with state.lock:
            state.next_id += 1
            request_id = f's{state.next_id}'
            event = threading.Event()
            state.pending[request_id] = [event, None]
        push({'jsonrpc': '2.0', 'id': request_id, 'method': 'ping'})
        event.wait(10)
        answer = state.pending.pop(request_id)[1]
        return {'content': [{'type': 'text', 'text': json.dumps(answer, sort_keys=True)}]}
    return None


def answer_request(state, message, push):
    method = message.get('method')
    if method == 'initialize':
        return {'protocolVersion': message['params']['protocolVersion'], 'capabilities': {'tools': {}},
                'serverInfo': {'name': 'reference-http', 'version': '2.0.0'}}
    if method == 'tools/list':
        return {'tools': TOOLS}
    if method == 'ping':
        return {}
    if method == 'tools/call':
        params = message.get('params') or {}
        return call_tool(state, params.get('name'), params.get('arguments') or {}, push)
    return None


def make_handler(state):
    options = state.options

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *args):
            return None

        def _body(self):
            length = int(self.headers.get('Content-Length') or 0)
            return self.rfile.read(length) if length else b''

        def _record(self, body=b''):
            try:
                parsed = json.loads(body) if body else None
            except ValueError:
                parsed = urllib.parse.parse_qs(body.decode())
            state.record({'method': self.command, 'path': self.path,
                          'session': self.headers.get('Mcp-Session-Id'),
                          'version': self.headers.get('MCP-Protocol-Version'),
                          'authorization': self.headers.get('Authorization'),
                          'last_event_id': self.headers.get('Last-Event-ID'),
                          'body': parsed})

        def _send(self, status, body=b'', kind='application/json', extra=()):
            self.send_response(status)
            if body or status != 202:
                self.send_header('Content-Type', kind)
            for name, value in extra:
                self.send_header(name, value)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def _base(self):
            return f'http://127.0.0.1:{self.server.server_address[1]}'

        def _authorized(self):
            if options.oauth:
                token = (self.headers.get('Authorization') or '').removeprefix('Bearer ')
                with state.lock:
                    left = state.access.get(token, 0)
                    if left > 0:
                        state.access[token] = left - 1
                if left > 0:
                    return True
                metadata = f'{self._base()}/.well-known/oauth-protected-resource/mcp'
                self._send(401, b'{"error":"unauthorized"}',
                           extra=(('WWW-Authenticate', f'Bearer resource_metadata="{metadata}"'),))
                return False
            if options.token and self.headers.get('Authorization') != f'Bearer {options.token}':
                self._send(401, b'{"error":"unauthorized"}')
                return False
            return True

        def _sse_start(self, extra=()):
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Cache-Control', 'no-cache')
            for name, value in extra:
                self.send_header(name, value)
            self.send_header('Transfer-Encoding', 'chunked')
            self.end_headers()

        def _chunk(self, data):
            self.wfile.write(f'{len(data):x}\r\n'.encode() + data + b'\r\n')
            self.wfile.flush()

        def _event(self, message, event_id=None):
            text = ('' if event_id is None else f'id: {event_id}\n') + 'event: message\ndata: ' + json.dumps(message)
            self._chunk(text.encode() + b'\n\n')

        def _end_chunks(self):
            self.wfile.write(b'0\r\n\r\n')
            self.wfile.flush()

        # --- Streamable HTTP ---

        def _json(self, status, data):
            self._send(status, json.dumps(data).encode())

        def _issue(self):
            access, refresh = uuid.uuid4().hex, uuid.uuid4().hex
            with state.lock:
                state.access[access] = options.token_uses
                state.refresh.add(refresh)
            return {'access_token': access, 'token_type': 'Bearer', 'refresh_token': refresh, 'expires_in': 60}

        def _oauth_get(self):
            path, _, query = self.path.partition('?')
            base = self._base()
            if path == '/.well-known/oauth-protected-resource/mcp':
                return self._json(200, {'resource': f'{base}/mcp', 'authorization_servers': [f'{base}/as']})
            if path == '/.well-known/oauth-authorization-server/as':
                return self._json(200, {'issuer': f'{base}/as', 'authorization_endpoint': f'{base}/as/authorize',
                                        'token_endpoint': f'{base}/as/token',
                                        'registration_endpoint': f'{base}/as/register',
                                        'code_challenge_methods_supported': ['S256']})
            if path == '/as/authorize':
                params = {name: values[0] for name, values in urllib.parse.parse_qs(query).items()}
                if params.get('client_id') not in state.clients or params.get('code_challenge_method') != 'S256':
                    return self._json(400, {'error': 'invalid_request'})
                code = uuid.uuid4().hex
                state.codes[code] = (params['client_id'], params['code_challenge'], params['redirect_uri'],
                                     params.get('resource'))
                location = params['redirect_uri'] + '?' + urllib.parse.urlencode({'code': code, 'state': params['state']})
                return self._send(302, b'', extra=(('Location', location),))
            return None

        def _oauth_post(self, body):
            path = self.path.partition('?')[0]
            if path == '/as/register':
                client = 'client-' + uuid.uuid4().hex[:8]
                state.clients.add(client)
                return self._json(201, {'client_id': client, 'token_endpoint_auth_method': 'none',
                                        'redirect_uris': json.loads(body)['redirect_uris']})
            if path == '/as/token':
                form = {name: values[0] for name, values in urllib.parse.parse_qs(body.decode()).items()}
                if form.get('grant_type') == 'authorization_code':
                    entry = state.codes.pop(form.get('code'), None)
                    digest = base64.urlsafe_b64encode(hashlib.sha256(form.get('code_verifier', '').encode()).digest())
                    if entry is None or entry[0] != form.get('client_id') or entry[2] != form.get('redirect_uri') or \
                            digest.decode().rstrip('=') != entry[1] or entry[3] != f'{self._base()}/mcp':
                        return self._json(400, {'error': 'invalid_grant'})
                    return self._json(200, self._issue())
                if form.get('grant_type') == 'refresh_token':
                    with state.lock:
                        known = form.get('refresh_token') in state.refresh
                        state.refresh.discard(form.get('refresh_token'))
                    if not known:
                        return self._json(400, {'error': 'invalid_grant'})
                    return self._json(200, self._issue())
                return self._json(400, {'error': 'unsupported_grant_type'})
            return None

        def do_POST(self):
            body = self._body()
            self._record(body)
            if options.oauth and self.path.startswith('/as/'):
                return self._oauth_post(body)
            if not self._authorized():
                return
            if options.mode == 'legacy':
                return self._legacy_post(body)
            messages = json.loads(body)
            messages = messages if isinstance(messages, list) else [messages]
            session = self.headers.get('Mcp-Session-Id')
            with state.lock:
                state.requests += 1
                expired = options.expire_after and state.requests > options.expire_after
            initialize = any(m.get('method') == 'initialize' for m in messages)
            if not initialize and (session not in state.sessions or expired):
                if expired:
                    state.sessions.pop(session, None)
                return self._send(404, b'{"error":"unknown session"}')
            for message in messages:
                if 'method' not in message and message.get('id') in state.pending:
                    entry = state.pending[message['id']]
                    entry[1] = message.get('result', {'error': message.get('error')})
                    entry[0].set()
            requests = [m for m in messages if 'method' in m and 'id' in m]
            if not requests:
                return self._send(202)
            extra = ()
            if initialize:
                session = uuid.uuid4().hex
                state.sessions[session] = True
                with state.lock:
                    state.requests = 0
                extra = (('Mcp-Session-Id', session),)
            call = [m for m in requests if m.get('method') == 'tools/call']
            if call and options.sse:
                self._sse_start(extra)
                token = ((call[0].get('params') or {}).get('_meta') or {}).get('progressToken')
                if token is not None:
                    self._event({'jsonrpc': '2.0', 'method': 'notifications/progress',
                                 'params': {'progressToken': token, 'progress': 1, 'total': 2}})
                for message in requests:
                    result = answer_request(state, message, self._event)
                    self._event({'jsonrpc': '2.0', 'id': message['id'], 'result': result})
                self._end_chunks()
                return
            replies = []
            for message in requests:
                result = answer_request(state, message, lambda pushed: None)
                if result is None:
                    replies.append({'jsonrpc': '2.0', 'id': message['id'],
                                    'error': {'code': -32601, 'message': 'no such method'}})
                else:
                    replies.append({'jsonrpc': '2.0', 'id': message['id'], 'result': result})
            data = json.dumps(replies if len(replies) > 1 else replies[0]).encode()
            self._send(200, data, extra=extra)

        def do_GET(self):
            self._record()
            if options.oauth and (self.path.startswith('/.well-known/') or self.path.startswith('/as/')):
                if self._oauth_get() is None:
                    self._send(404, b'')
                return None
            if not self._authorized():
                return
            if options.mode == 'legacy':
                return self._legacy_stream()
            if options.no_get:
                return self._send(405, b'')
            session = self.headers.get('Mcp-Session-Id')
            if session not in state.sessions:
                return self._send(404, b'{"error":"unknown session"}')
            self._sse_start()
            self._event({'jsonrpc': '2.0', 'method': 'notifications/message',
                         'params': {'level': 'info', 'data': 'listening'}}, event_id='e1')
            try:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline and session in state.sessions:
                    time.sleep(0.2)
                    self._chunk(b': keepalive\n\n')
                self._end_chunks()
            except OSError:
                return

        def do_DELETE(self):
            self._record()
            state.sessions.pop(self.headers.get('Mcp-Session-Id'), None)
            self._send(200, b'{}')

        # --- старый HTTP+SSE ---

        def _legacy_stream(self):
            if not self.path.startswith('/sse'):
                return self._send(404, b'')
            session = uuid.uuid4().hex
            outgoing = queue.Queue()
            state.streams[session] = outgoing
            self._sse_start()
            self._chunk(f'event: endpoint\ndata: /messages?session={session}\n\n'.encode())
            try:
                while True:
                    try:
                        message = outgoing.get(timeout=0.2)
                    except queue.Empty:
                        self._chunk(b': keepalive\n\n')
                        continue
                    if message is None:
                        self._end_chunks()
                        return
                    self._event(message)
            except OSError:
                return

        def _legacy_post(self, body):
            session = self.path.partition('session=')[2]
            outgoing = state.streams.get(session)
            if outgoing is None:
                return self._send(404, b'')
            message = json.loads(body)
            self._send(202)
            if 'method' in message and 'id' in message:
                def run():
                    result = answer_request(state, message, outgoing.put)
                    outgoing.put({'jsonrpc': '2.0', 'id': message['id'], 'result': result})
                threading.Thread(target=run, daemon=True).start()
            elif 'method' not in message and message.get('id') in state.pending:
                entry = state.pending[message['id']]
                entry[1] = message.get('result')
                entry[0].set()

    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--mode', default='streamable', choices=('streamable', 'legacy'))
    parser.add_argument('--sse', action='store_true')
    parser.add_argument('--token')
    parser.add_argument('--no-get', action='store_true')
    parser.add_argument('--expire-after', type=int, default=0)
    parser.add_argument('--log')
    parser.add_argument('--oauth', action='store_true')
    parser.add_argument('--token-uses', type=int, default=1000)
    options = parser.parse_args()
    state = State(options)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), make_handler(state))
    server.daemon_threads = True
    sys.stdout.write(f'PORT {server.server_address[1]}\n')
    sys.stdout.flush()
    server.serve_forever()


if __name__ == '__main__':
    main()
