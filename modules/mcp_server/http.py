# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Streamable HTTP поверх зарегистрированных актов net."""

from dataclasses import dataclass, field
from hmac import compare_digest
from urllib.parse import urlsplit

from kernel.acts.errors import TalonError

from modules.mcp_server import protocol, state

LISTEN = 'net.http_server.listen'
ACCEPT_BEGIN = 'net.http_server.accept.begin'
ACCEPT_NEXT = 'net.http_server.accept.next'
ACCEPT_FINISH = 'net.http_server.accept.finish'
SEND = 'net.http_server.send'
CLOSE = 'net.http_server.close'
SESSION = 'mcp-session-id'
VERSION = 'mcp-protocol-version'
ENDPOINT = '/mcp'
JSON = 'application/json'


@dataclass
class Incoming:
    method: str
    headers: dict
    deadline: float
    body: bytearray = field(default_factory=bytearray)


async def _act(name, *args):
    return (await state.CTX.kernel_get_act_atomic(name).run_async(*args)).value


async def _release(name, talon):
    try:
        await _act(name, talon)
    except TalonError:
        return  # net уже освободил ресурс при удалении его владельца.


class Http:
    def __init__(self, server, address, port, cert, key, token):
        self.server = server
        self.bind = port, address, cert, key
        self.token = token.encode('utf-8')
        self.incoming = {}

    async def run(self):
        listener = await _act(LISTEN, *self.bind, None, None, None, None)
        try:
            iterator = await _act(ACCEPT_BEGIN, listener)
            try:
                while True:
                    piece = await _act(ACCEPT_NEXT, iterator)
                    if piece.get('done'):
                        return
                    await self._accept(piece)
            finally:
                await _release(ACCEPT_FINISH, iterator)
        finally:
            await _release(CLOSE, listener)

    async def _accept(self, piece):
        talon = piece['session']
        limits = state.SETTINGS.limits
        now = state.CTX.kernel_get_coarse_time_atomic().monotonic
        if 'method' in piece:
            headers = {key.lower(): value for key, value in piece['headers'].items()}
            status, reply_headers = self._check(piece['path'], headers)
            if status:
                self.server.spawn(self._send, talon, status, reply_headers)
                return
            # При разрыве TCP net перестаёт выдавать порции без завершающего элемента.
            if self.incoming:
                for stale, previous in tuple(self.incoming.items()):
                    if previous.deadline <= now:
                        del self.incoming[stale]
                        self.server.spawn(self._send, stale, 408)
            if piece['more'] and len(self.incoming) >= limits.max_pending:
                self.server.spawn(self._send, talon, 503)
                return
            self.incoming[talon] = Incoming(piece['method'], headers, now + limits.request_body_timeout)
        request = self.incoming.get(talon)
        if request is None:
            return
        if request.deadline <= now:
            del self.incoming[talon]
            self.server.spawn(self._send, talon, 408)
            return
        fragment = piece['body']
        if len(request.body) + len(fragment) > limits.max_request_bytes:
            del self.incoming[talon]
            self.server.spawn(self._send, talon, 413)
            return
        request.body.extend(fragment)
        if not piece['more']:
            del self.incoming[talon]
            self.server.spawn(self._dispatch, talon, request)

    def _check(self, path, headers):
        if path != ENDPOINT:
            return 404, None
        origin = headers.get('origin')
        if origin is not None:
            try:
                parsed = urlsplit(origin)
                port, address, cert, _key = self.bind
                expected_port = 443 if cert else 80
                hosts = {address}
                if address in ('127.0.0.1', '::1'):
                    hosts.add('localhost')
                matches = (parsed.scheme == ('https' if cert else 'http')
                           and parsed.hostname in hosts and (parsed.port or expected_port) == port
                           and not (parsed.path or parsed.query or parsed.fragment or parsed.username))
            except ValueError:
                matches = False
            if not matches:
                return 403, None
        if self.token:
            header = headers.get('authorization', '')
            scheme, _, value = header.partition(' ')
            if scheme.lower() != 'bearer' or not compare_digest(value.encode('utf-8'), self.token):
                return 401, {'WWW-Authenticate': 'Bearer'}
        return None, None

    async def _dispatch(self, talon, request):
        method, headers = request.method, request.headers
        if method not in ('POST', 'DELETE'):
            await self._send(talon, 405, {'Allow': 'POST, DELETE'})
            return
        identifier = headers.get(SESSION)
        session = self.server.sessions.get(identifier) if identifier is not None else None
        if identifier is not None and session is None:
            await self._send(talon, 404)
            return
        version = headers.get(VERSION)
        if session is not None and version is not None and version != session.version.date:
            await self._send(talon, 400)
            return
        if method == 'DELETE':
            if session is None:
                await self._send(talon, 400)
                return
            del self.server.sessions[identifier]
            await session.cancel_all('Session closed', reply=False)
            await self._send(talon, 204)
            return
        if headers.get('content-type', '').split(';', 1)[0].strip().lower() != JSON:
            await self._send(talon, 415)
            return
        accept = headers.get('accept', '')
        if accept and not any(item.split(';', 1)[0].strip() in (JSON, 'application/*', '*/*')
                              for item in accept.lower().split(',')):
            await self._send(talon, 406)
            return
        is_new = session is None
        if is_new:
            if len(self.server.sessions) >= state.SETTINGS.limits.max_sessions:
                await self._send(talon, 503)
                return
            session = protocol.Session(self.server, http=True)
        reply = await session.process(bytes(request.body))
        output_headers = {'Content-Type': JSON}
        if is_new and session.version is not None:
            identifier = state.CTX.kernel_random_bytes_atomic(24).hex()
            self.server.sessions[identifier] = session
            output_headers['Mcp-Session-Id'] = identifier
        if reply is None:
            await self._send(talon, 202)
        else:
            await self._send(talon, 200, output_headers, reply)

    async def _send(self, talon, status, headers=None, data=b''):
        try:
            await _act(SEND, talon, status, headers, data, False, None)
        except (ConnectionError, TimeoutError, TalonError):
            return
