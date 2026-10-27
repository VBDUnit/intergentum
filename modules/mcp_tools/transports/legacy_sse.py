# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Старый транспорт HTTP+SSE (спека MCP 2024-11-05 «Transports → HTTP with SSE»; поддержан ради совместимости с
существующими серверами, вердикт арх §7).

Клиент открывает поток `GET` (`Accept: text/event-stream`). Первое событие `endpoint` несёт адрес для сообщений
клиента — их шлют `POST` телом JSON (ответ сервера на `POST` — `202`, тело не читается). Все ответы и сообщения
сервера приходят событиями `message` того же потока. Конец потока — конец канала. «Подъём» — новый поток и новое
рукопожатие.
"""
from kernel.acts.errors import ActNotRegisteredError, ActRefusedError
from kernel.clock import ClockWaitAbandonedError
from modules.mcp_tools.auth.static import authorizer_for
from modules.mcp_tools.lib.mcpwire import framing, urls
from modules.mcp_tools.lib import mcpwire
from modules.mcp_tools.transports.base import HINTS, Transport, TransportClosedError
from modules.mcp_tools.transports.http import ACCEPT_SSE, JSON_TYPE, REQUEST, STREAM_BEGIN, STREAM_FINISH, STREAM_NEXT
from sync.async_floor import AsyncManualResetEvent

ENDPOINT_EVENT = 'endpoint'
#: Сколько байт тела ошибки показать в причине.
ERROR_EXCERPT = 300


class LegacySseTransport(Transport):
    name = 'sse'
    liftable = True
    #: Наружу — тело JSON; поток сервера режет свой кадрировщик SSE (`_stream`).
    FRAMER = framing.JsonBodyFramer

    def __init__(self, *args):
        super().__init__(*args)
        self.authorizer = authorizer_for(self.ctx, self.server, self.settings)
        self.endpoint = None
        self._talon = None
        self._closed = False
        self._failure = ''
        self._ready = AsyncManualResetEvent(f'mcp_tools.sse_endpoint.{self.server.name}')
        self._stream = framing.SseFramer(max_frame=self.framer.max_frame, batches=True)

    @property
    def _timeout(self):
        seconds = self.settings.http.read_timeout_sec
        return float(seconds) if seconds > 0 else None

    def _alive(self):
        return self.ctx.is_alive and not self._closed

    async def _open_stream(self):
        """Поток `GET`; `401` — авторизации один шанс и повтор (как у Streamable HTTP)."""
        for attempt in (1, 2):
            headers = await self.authorizer.headers_async()
            headers['Accept'] = ACCEPT_SSE
            try:
                opened = (await self.act(STREAM_BEGIN).run_async('GET', self.server.url, headers, b'', self._timeout,
                                                                 None, None, hints=HINTS)).value
            except ActNotRegisteredError as error:
                raise TransportClosedError(f'сетевой транспорт недоступен: {error}') from None
            except (OSError, ActRefusedError) as error:
                raise TransportClosedError(f'GET {self.server.url}: {type(error).__name__}: {error}') from None
            if opened['status'] != 401:
                return opened
            self._talon = opened['talon']
            await self._finish()
            if attempt == 2 or not await self.authorizer.unauthorized_async(opened['status'], opened['headers']):
                raise TransportClosedError(self.authorizer.refusal or 'сервер отказал в доступе (401): нужна авторизация')
        return None

    async def open_async(self):
        opened = await self._open_stream()
        self._talon = opened['talon']
        kind = (opened['headers'].get('content-type') or '').split(';', 1)[0].strip().lower()
        if opened['status'] != 200 or kind != ACCEPT_SSE:
            await self._finish()
            raise TransportClosedError(f'поток сервера не открылся: HTTP {opened["status"]}, {kind or "без типа"}')
        self.ctx.kernel_spawn_task_non_atomic(self._pump, name=f'mcp: поток сервера {self.server.name}')
        try:
            if not await self.ctx.kernel_create_stopwatch_atomic(self.settings.protocol.request_timeout_sec).wait_async(
                    self._ready, sanity=lambda: self.ctx.is_alive):
                raise TransportClosedError('сервер не назвал адрес для сообщений (события endpoint нет)')
        except ClockWaitAbandonedError:
            raise TransportClosedError('модуль выгружается') from None
        if self._closed:
            raise TransportClosedError(self._failure or 'поток сервера закрылся до адреса для сообщений')

    async def _finish(self):
        talon, self._talon = self._talon, None
        if talon is not None:
            try:
                await self.act(STREAM_FINISH).run_async(talon, hints=HINTS)
            except (OSError, ActRefusedError, KeyError):
                pass

    async def _pump(self):
        reason = 'сервер закрыл поток'
        try:
            while self._alive() and self._talon is not None:
                piece = (await self.act(STREAM_NEXT).run_async(self._talon, hints=HINTS)).value
                if piece['data']:
                    items = []
                    for item in self._stream.feed(piece['data']):
                        if isinstance(item, framing.SseEvent):
                            if item.event == ENDPOINT_EVENT and self.endpoint is None:
                                try:
                                    self.endpoint = urls.join(self.server.url, item.data)
                                except mcpwire.McpWireError as error:
                                    reason = f'адрес для сообщений не годится: {error}'
                                    return
                                self._ready.set()
                        else:
                            items.append(item)
                    if items:
                        await self.on_items(items)
                if piece['done']:
                    return
        except (OSError, ActRefusedError, framing.FramingError) as error:
            reason = f'поток оборвался: {type(error).__name__}: {error}'
        finally:
            if self.ctx.is_alive:
                await self._finish()
                if not self._closed:
                    self._closed = True
                    self._failure = reason
                    self._ready.set()
                    self.on_closed(reason)

    async def send_async(self, data):
        if self._closed or self.endpoint is None:
            raise TransportClosedError(self._failure or f'канал до сервера {self.server.name!r} закрыт')
        headers = await self.authorizer.headers_async()
        headers['Content-Type'] = JSON_TYPE
        try:
            answer = (await self.act(REQUEST).run_async('POST', self.endpoint, headers, data, self._timeout, None, None,
                                                        hints=HINTS)).value
        except (OSError, ActRefusedError) as error:
            raise TransportClosedError(f'POST {self.endpoint}: {type(error).__name__}: {error}') from None
        if answer['status'] >= 400:
            text = answer['body'][:ERROR_EXCERPT].decode('utf-8', errors='replace').strip()
            raise TransportClosedError(f'сервер ответил HTTP {answer["status"]}' + (f': {text}' if text else ''))
        return None

    def alive(self):
        return self._alive()

    async def close_async(self):
        self._closed = True
        if self.ctx.is_alive:
            await self._finish()
