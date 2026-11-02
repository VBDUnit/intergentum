# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Маршруты живой картины (ТЗ gui §7, §8; `protocol.md` §3): поток записей `GET /api/stream`, свежий снимок
`GET /api/snapshot`, тела бинарных чанков по знаку тела `GET /api/body/<знак>`. Все — под токеном (проверяет `Routes`).

Тело — только по знаку из своих кадров (ответ архитектора на В3): поиска чанка по миру у модуля нет и не нужно; чанк
умер — 404. Тип — из подсказки типа чанка; страница браузера содержимое тела как HTML не исполняет никогда
(`nosniff`, песочница CSP, HTML и XHTML — текстом)."""
import asyncio

from modules.gui.server import auth
from modules.gui.server import channel
from modules.gui.server.stream import (DROP_BACKPRESSURE, DROP_CLOSED, DROP_REPLACED, DROP_WRITE_TIMEOUT,
                                       Session)
from kernel.notifications import SEVERITY_INFO

BINARY = 'application/octet-stream'
STREAM_HEADERS = {'content-type': BINARY, 'cache-control': 'no-store', 'x-content-type-options': 'nosniff'}
BODY_PREFIX = '/api/body/'
#: Окно чтения тела и порция ответа — 64 КиБ (как у статики).
WINDOW = 64 * 1024
#: Подсказки типа, которые браузер исполнил бы как документ — отдаются текстом.
DOCUMENT_TYPES = ('text/html', 'application/xhtml', 'text/xml', 'application/xml')
IMMUTABLE = 'private, max-age=31536000, immutable'


def body_content_type(hint):
    hint = (hint or '').strip().lower()
    if '/' not in hint:
        return BINARY
    if hint.startswith(DOCUMENT_TYPES):
        return 'text/plain; charset=utf-8'
    return hint


class LiveRoutes:
    def __init__(self, ctx, transport, broadcaster, settings, write_timeout, hello, connected=None):
        self._ctx = ctx
        self._transport = transport
        self._broadcaster = broadcaster
        self._settings = settings
        self._timeout = write_timeout
        #: `hello(session, position) → value` — личное уведомление нового потока (собирает сервер).
        self._hello = hello
        #: `connected(session)` — личные уведомления подключившемуся окну после `hello` (текущие ожидания).
        self._connected = connected

    def register(self, routes):
        routes.api[('GET', '/api/stream')] = self.stream
        routes.api[('GET', '/api/snapshot')] = self.snapshot
        routes.api_prefixes.append(('GET', BODY_PREFIX, self.body))

    # --- поток ---

    def _session(self, request, user):
        """Сессия по `?session=` или новая (бекенд перезапущен, первое окно) → (сессия, новая ли)."""
        found, session = self._broadcaster.sessions.try_get(request.query.get('session', ''))
        if found:
            session.address = request.address
            return session, False
        session = Session(auth.random_hex(self._ctx, 16), user, request.address)
        self._broadcaster.sessions.set(session.id, session)
        return session, True

    @staticmethod
    def _since(request):
        text = request.query.get('from', '')
        return int(text) if text.isdigit() else None

    async def stream(self, request, user, body):
        session, new = self._session(request, user)
        since = None if new else self._since(request)
        first = (lambda position: channel.notice(None, 'hello', self._hello(session, position))) if new else None
        request.started = True
        await self._transport.send(request.session, 200, STREAM_HEADERS, b'', True, self._timeout)
        outbox = await self._broadcaster.attach(session, since, first)
        if self._connected is not None:
            self._connected(session, not new)
        self._ctx.kernel_notify_atomic(SEVERITY_INFO, 'gui.session_connected',
                                       {'session': session.id, 'user': session.user, 'resumed': not new})
        reason = DROP_CLOSED
        limit = self._settings.stream.session_buffer_max
        try:
            while True:
                block = await self._broadcaster.next_block(outbox)
                if block is None:
                    reason = DROP_REPLACED
                    await self._transport.send(request.session, None, None, b'', False, self._timeout)
                    break
                pending = await self._transport.send(request.session, None, None, block, True, self._timeout)
                if pending > limit:
                    reason = DROP_BACKPRESSURE
                    await self._transport.close(request.session)
                    break
        except ConnectionError:
            reason = DROP_CLOSED
        except TimeoutError:
            reason = DROP_WRITE_TIMEOUT
        except asyncio.CancelledError:
            reason = None               # сервер гаснет вместе с телом тула: докладывать об уходе окна некому и незачем
            raise
        finally:
            self._broadcaster.detach(session, outbox)
            if reason is not None:
                self._broadcaster.notify_dropped(session, reason)

    # --- снимок ---

    async def snapshot(self, request, user, body):
        block = await self._broadcaster.snapshot()
        request.started = True
        await self._transport.send(request.session, 200, STREAM_HEADERS, block, False, self._timeout)

    # --- тела ---

    async def body(self, request, user, body):
        token = request.path[len(BODY_PREFIX):]
        chunk = self._broadcaster.chunk_of(token) if token else None
        if chunk is None:
            request.started = True
            await self._transport.send(request.session, 404, {'content-type': 'text/plain; charset=utf-8'},
                                       b'not available', False, self._timeout)
            return
        download = request.query.get('download') == '1'
        headers = {'content-type': BINARY if download else body_content_type(chunk.type_hint),
                   'cache-control': IMMUTABLE, 'x-content-type-options': 'nosniff',
                   'content-security-policy': 'sandbox'}
        if download:
            headers['content-disposition'] = 'attachment'
        size = chunk.size
        offset = 0
        status = 200
        request.started = True
        while True:
            length = min(WINDOW, size - offset)
            data = bytes(await chunk.read_async(offset, length)) if length > 0 else b''
            offset += len(data)
            last = offset >= size or not data
            await self._transport.send(request.session, status, headers if status else None, data, not last,
                                       self._timeout)
            if last:
                return
            status = None
