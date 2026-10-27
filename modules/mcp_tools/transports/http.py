# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Транспорт Streamable HTTP (спека MCP 2025-03-26 / 2025-06-18 «Transports → Streamable HTTP») на актах модуля `net`
(`net.http_client.stream.*`, `net.http_client.request`; модуль `net` — мягкая зависимость: нет его — подъём сервера
честно отказывает «акт не зарегистрирован»).

Одна точка сервера. Каждое сообщение клиента — `POST` с `Accept: application/json, text/event-stream`. Ответы:
- `202` — принято, тела нет (уведомления и ответы клиента);
- `application/json` — ответ (или пачка) телом целиком;
- `text/event-stream` — поток SSE: в нём запросы и уведомления сервера, затем ответ. Поток читает задача модуля, а
  `send_async` возвращается сразу.

Сессия: заголовок `Mcp-Session-Id` из ответа на рукопожатие идёт во всех следующих запросах. Ответ `404` на запрос с
сессией — сессия истекла: канал закрыт, следующий вызов аватара начнёт новую сессию. Заголовок `MCP-Protocol-Version`
— с версией, которая его знает. После рукопожатия (настройка `[http].listen`) открывается поток `GET` для сообщений
сервера по своей инициативе: `405` — у сервера такого нет; оборвался — переподключение через `retry` сервера или
`[http].reconnect_sec` с `Last-Event-ID` (возобновление по спеке). Закрытие — `DELETE` сессии.

«Подъём» сетевого сервера — новое рукопожатие (процесса у модуля нет). Заголовки авторизации — у `Authorizer`
(`auth/`): читаются на каждый запрос; ответ `401` — авторизации один шанс что-то исправить и повтор.
"""
from kernel.acts.errors import ActNotRegisteredError, ActRefusedError
from kernel.clock import ClockWaitAbandonedError
from modules.mcp_tools.auth.static import authorizer_for
from modules.mcp_tools.lib.mcpwire import framing
from modules.mcp_tools.transports.base import HINTS, Transport, TransportClosedError
from sync.collections_rw import ReadWriteSet

STREAM_BEGIN = 'net.http_client.stream.begin'
STREAM_NEXT = 'net.http_client.stream.next'
STREAM_FINISH = 'net.http_client.stream.finish'
REQUEST = 'net.http_client.request'
SESSION_HEADER = 'Mcp-Session-Id'
VERSION_HEADER = 'MCP-Protocol-Version'
ACCEPT_POST = 'application/json, text/event-stream'
ACCEPT_SSE = 'text/event-stream'
JSON_TYPE = 'application/json'
#: Сколько байт тела ошибки HTTP показать в причине: сервер обычно объясняет отказ одной строкой.
ERROR_EXCERPT = 300
#: Нижняя граница паузы переподключения, секунды: сервер с `retry: 0` и падающим потоком иначе получал бы запросы
#: без передышки.
MIN_RECONNECT = 1.0
#: Срок закрытия сессии `DELETE`, секунды: вежливость, а не условие — сервер, не ответивший за пять секунд, сам
#: забудет сессию по своему сроку.
DELETE_TIMEOUT = 5.0


def _content_type(headers):
    return (headers.get('content-type') or '').split(';', 1)[0].strip().lower()


class StreamableHttpTransport(Transport):
    name = 'streamable_http'
    liftable = True
    FRAMER = framing.JsonBodyFramer

    def __init__(self, *args):
        super().__init__(*args)
        self.authorizer = authorizer_for(self.ctx, self.server, self.settings)
        self.session_id = None
        self.version_header = None
        self._closed = False
        self._failure = ''
        self._talons = ReadWriteSet('mcp_tools.http_streams')
        self._listener = None
        self._last_event_id = None

    @property
    def _timeout(self):
        seconds = self.settings.http.read_timeout_sec
        return float(seconds) if seconds > 0 else None

    def _alive(self):
        return self.ctx.is_alive and not self._closed

    async def _headers(self, accept, extra=()):
        headers = await self.authorizer.headers_async()
        headers['Accept'] = accept
        if self.session_id is not None:
            headers[SESSION_HEADER] = self.session_id
        if self.version_header is not None:
            headers[VERSION_HEADER] = self.version_header
        headers.update(extra)
        return headers

    async def _begin(self, method, accept, body=b'', extra=()):
        """Открыть ответ потоком → `{talon, status, headers}`; `401` — авторизации один шанс и повтор."""
        for attempt in (1, 2):
            headers = await self._headers(accept, extra)
            if body:
                headers['Content-Type'] = JSON_TYPE
            try:
                opened = (await self.act(STREAM_BEGIN).run_async(method, self.server.url, headers, body,
                                                                 self._timeout, None, None, hints=HINTS)).value
            except ActNotRegisteredError as error:
                raise TransportClosedError(f'сетевой транспорт недоступен: {error}') from None
            except (OSError, ActRefusedError) as error:
                raise TransportClosedError(f'{method} {self.server.url}: {type(error).__name__}: {error}') from None
            if opened['status'] == 401 and attempt == 1:
                await self._finish(opened['talon'])
                if await self.authorizer.unauthorized_async(opened['status'], opened['headers']):
                    continue
                raise TransportClosedError(self.authorizer.refusal or
                                           'сервер отказал в доступе (401): нужна авторизация')
            return opened
        raise TransportClosedError('сервер отказал в доступе (401) и после повторной авторизации')

    async def _finish(self, talon):
        self._talons.try_remove(talon)
        try:
            await self.act(STREAM_FINISH).run_async(talon, hints=HINTS)
        except (OSError, ActRefusedError, KeyError):
            pass                                    # ответ уже закрыт своим концом или закрытием канала

    async def _read_all(self, talon):
        out = bytearray()
        while True:
            piece = (await self.act(STREAM_NEXT).run_async(talon, hints=HINTS)).value
            out += piece['data']
            if len(out) > self.framer.max_frame:
                raise TransportClosedError(f'тело ответа сервера больше {self.framer.max_frame} байт')
            if piece['done']:
                return bytes(out)

    async def _pump(self, talon, framer):
        """Читатель потока SSE: события — соединению; конец потока, обрыв, закрытие канала — выход."""
        try:
            while self._alive():
                piece = (await self.act(STREAM_NEXT).run_async(talon, hints=HINTS)).value
                if piece['data']:
                    items = framer.feed(piece['data'])
                    if framer.last_event_id is not None:
                        self._last_event_id = framer.last_event_id
                    messages = [item for item in items if not isinstance(item, framing.SseEvent)]
                    if messages:
                        await self.on_items(messages)
                if piece['done']:
                    return
        except (OSError, ActRefusedError, framing.FramingError):
            return                                  # поток оборвался: ждущие получат своё по смерти канала или сроку
        finally:
            if self.ctx.is_alive:
                await self._finish(talon)

    async def open_async(self):
        self._closed = False
        return None

    def negotiated(self, info):
        if info.version.version_header:
            self.version_header = info.version.date
        if self.settings.http.listen and self._listener is None:
            self._listener = self.ctx.kernel_spawn_task_non_atomic(self._listen_async,
                                                                   name=f'mcp: поток сервера {self.server.name}')

    async def send_async(self, data):
        if self._closed:
            raise TransportClosedError(self._failure or f'канал до сервера {self.server.name!r} закрыт')
        opened = await self._begin('POST', ACCEPT_POST, data)
        talon, status, headers = opened['talon'], opened['status'], opened['headers']
        session = headers.get(SESSION_HEADER.lower())
        if session and self.session_id is None:
            self.session_id = session
        if status == 404 and self.session_id is not None:
            await self._finish(talon)
            self._expire('сессия сервера истекла (404) — следующий вызов начнёт новую')
            raise TransportClosedError(self._failure)
        if status >= 400:
            body = await self._read_all(talon)
            await self._finish(talon)
            text = body[:ERROR_EXCERPT].decode('utf-8', errors='replace').strip()
            raise TransportClosedError(f'сервер ответил HTTP {status}' + (f': {text}' if text else ''))
        kind = _content_type(headers)
        if kind == ACCEPT_SSE:
            self._talons.add(talon)
            framer = framing.SseFramer(max_frame=self.framer.max_frame, batches=True)
            self.ctx.kernel_spawn_task_non_atomic(self._pump, talon, framer,
                                                  name=f'mcp: ответ сервера {self.server.name}')
            return None
        body = await self._read_all(talon)
        await self._finish(talon)
        if status == 202 or not body.strip():
            return None
        items = self.framer.decode(body)
        if items:
            await self.on_items(items)
        return None

    async def _listen_async(self):
        """Поток `GET` сообщений сервера по своей инициативе: держится, пока канал жив; `405` — у сервера его нет."""
        try:
            while self._alive():
                try:
                    extra = {'Last-Event-ID': self._last_event_id} if self._last_event_id else {}
                    opened = await self._begin('GET', ACCEPT_SSE, extra=extra)
                except TransportClosedError:
                    opened = None
                if opened is not None:
                    status, talon = opened['status'], opened['talon']
                    if status == 405:
                        await self._finish(talon)
                        return None
                    if status == 404 and self.session_id is not None:
                        await self._finish(talon)
                        self._expire('сессия сервера истекла (404) — следующий вызов начнёт новую')
                        return None
                    if status == 200 and _content_type(opened['headers']) == ACCEPT_SSE:
                        self._talons.add(talon)
                        framer = framing.SseFramer(max_frame=self.framer.max_frame, batches=True)
                        await self._pump(talon, framer)
                        retry = framer.retry
                    else:
                        await self._finish(talon)
                        retry = None
                else:
                    retry = None
                pause = max(retry / 1000.0, MIN_RECONNECT) if retry is not None else float(self.settings.http.reconnect_sec)
                await self.ctx.kernel_create_stopwatch_atomic(pause).wait_async(sanity=self._alive)
        except ClockWaitAbandonedError:
            return None
        return None

    def _expire(self, reason):
        if self._closed:
            return
        self._closed = True
        self._failure = reason
        self.on_closed(reason)

    def alive(self):
        return self._alive()

    async def close_async(self):
        """Закрыть: висящие чтения проснутся (закрытие ответа будит `next`), сессии — `DELETE` (вежливость)."""
        already = self._closed
        self._closed = True
        if not self.ctx.is_alive:
            return
        for talon in self._talons.snapshot():
            await self._finish(talon)
        if self.session_id is not None and not already:
            try:
                headers = await self._headers(JSON_TYPE)
                await self.act(REQUEST).run_async('DELETE', self.server.url, headers, b'', DELETE_TIMEOUT, None, None,
                                                  hints=HINTS)
            except (OSError, ActRefusedError, ActNotRegisteredError):
                pass                                # сервер недоступен — забудет сессию по своему сроку
