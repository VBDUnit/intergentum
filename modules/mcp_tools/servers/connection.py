# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Соединение с сервером MCP: транспорт + сессия клиента (`mcpwire`) — одна жизнь сервера от подъёма до смерти.

Подъём (`start_async`): открыть транспорт → `initialize` → `notifications/initialized` → опрос тулов, ресурсов и
промптов (постранично). Запрос (`request_async`) — сообщение уходит транспортом, ответ ждётся событием слоя `sync/`
под секундомером ядра; отмена ожидающего (таймаут тула, удаление активности) отправляет серверу
`notifications/cancelled`. Входящее разбирает сессия: ответы будят ждущих, запросы сервера — ответ своим
обработчиком (сейчас `ping`; прочее — «метод не поддерживается»), уведомления — обработчиками модуля. Смерть канала
снимает все ждущие запросы с причиной «сервер MCP упал» и прибирает процесс.

Состояние соединения меняется только в цикле событий ядра (насосы транспорта, тела тулов, задачи модуля — все там),
поэтому между проверкой и записью без `await` гонки нет.
"""
from kernel.clock import ClockWaitAbandonedError
from kernel.notifications import SEVERITY_WARNING
from modules.mcp_tools.feedback import limits
from modules.mcp_tools.feedback.inhibitor import Inhibitor, pause_async
from modules.mcp_tools.lib import mcpwire
from modules.mcp_tools.lib.mcpwire import framing, session as wire_session, tools as wire_tools, versions
from modules.mcp_tools.lib.mcpwire.errors import INTERNAL_ERROR
from modules.mcp_tools.transports import TRANSPORTS
from modules.mcp_tools.transports.base import TransportClosedError
from sync.async_floor import AsyncManualResetEvent
from sync.collections_rw import ReadWriteDict

CLIENT_NAME = 'mcp_tools'
#: Потолок страниц одного списка: сервер с ошибкой в курсоре отдавал бы страницы бесконечно; сто страниц — тысячи
#: тулов, далеко за любым законным сервером.
MAX_PAGES = 100
MB = 1024 * 1024


class ServerDownError(ConnectionError):
    """Сервер умер или канал до него закрылся, пока ждали ответа: ответ внешнего мира."""


class CallTimeoutError(TimeoutError):
    """Сервер не ответил за отведённое время."""


class RequestRefused(Exception):
    """Запрос сервера к клиенту не исполнен: `code` и `message` — ответу-ошибке JSON-RPC."""

    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__(message)


class ServerConnection:
    """`capabilities` — что клиент объявляет серверу (`client_capabilities`); `requests` и `notifications` —
    обработчики запросов и уведомлений сервера по методу (ставит менеджер серверов); `progress` — токены прогресса
    идущих вызовов → активность вызова; `limiter` — лимиты обратной связи этой жизни сервера; `inhibitor` —
    логарифмический ингибитор (пауза зачастившему серверу)."""

    def __init__(self, ctx, server, settings, capabilities=None):
        self.ctx = ctx
        self.server = server
        self.settings = settings
        allowed = versions.preferred(settings.protocol.versions)
        self.session = wire_session.ClientSession(versions=allowed, max_pending=settings.protocol.max_pending)
        transport_class = TRANSPORTS.get(server.transport)
        if transport_class is None:
            raise TransportClosedError(f'транспорт {server.transport!r} у модуля пока не поддержан')
        # Пачки на входе принимаются всегда: версия ещё не договорена, а сервер 2025-03-26 вправе их слать.
        framer = transport_class.FRAMER(max_frame=settings.protocol.max_frame_mb * MB, batches=True)
        self.transport = transport_class(ctx, server, settings, framer, self._on_items, self._on_closed)
        self.info = None
        self.tools = ()
        self.resources = ()
        self.prompts = ()
        self.failure = None
        self.details = ''
        self.dead = AsyncManualResetEvent(f'mcp_tools.dead.{server.name}')
        self.bad_frames = 0
        self.stale = False
        self.notifications = wire_session.HandlerRegistry()
        self.requests = wire_session.HandlerRegistry()
        self.capabilities = capabilities or {}
        self.progress = ReadWriteDict(f'mcp_tools.progress.{server.name}')
        self.limiter = limits.Limiter(ctx, server.name, settings, self._kill)
        self.inhibitor = Inhibitor(ctx, settings)

    @property
    def liftable(self):
        return self.transport.liftable

    def alive(self):
        return self.failure is None and self.transport.alive()

    def _sane(self):
        return self.ctx.is_alive

    # --- подъём ---

    async def start_async(self):
        await self.transport.open_async()
        message, call = self.session.initialize(
            {'name': CLIENT_NAME, 'version': mcpwire.__version__},
            self.capabilities, waiter=AsyncManualResetEvent('mcp_tools.reply'))
        await self._send(message)
        await self._wait(call, self.settings.protocol.request_timeout_sec)
        self.info, initialized = self.session.complete_initialize()
        self.transport.negotiated(self.info)
        await self._send(initialized)
        await self.refresh_async()
        return self.info

    async def _list(self, method, parse):
        items = []
        cursor = None
        for _ in range(MAX_PAGES):
            page, cursor = parse(await self.request_async(method, wire_tools.list_params(cursor),
                                                          timeout=self.settings.protocol.request_timeout_sec))
            items.extend(page)
            if cursor is None:
                return tuple(items)
        raise mcpwire.SessionError(f'{method}: больше {MAX_PAGES} страниц — курсор сервера не кончается')

    async def refresh_async(self):
        """Переопросить тулы, ресурсы и промпты (сервер сказал «список изменился»)."""
        self.tools = await self._list(wire_tools.TOOLS_LIST, wire_tools.tools_page)
        if self.info.supports('resources'):
            self.resources = await self._list_named(wire_tools.RESOURCES_LIST, 'resources')
        if self.info.supports('prompts'):
            self.prompts = await self._list_named(wire_tools.PROMPTS_LIST, 'prompts')

    async def _list_named(self, method, key):
        """Ресурсы и промпты — подсказки агенту, не условие работы: сервер, объявивший их и не отдавший, работает
        дальше без них — с предупреждением оператору."""
        try:
            return await self._list(method, lambda result: wire_tools.named_page(result, key))
        except (mcpwire.RemoteError, mcpwire.McpWireError) as error:
            self.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.list_failed',
                                          f'сервер MCP {self.server.name!r}: {method} не отдан ({error}); без них')
            return ()

    # --- запросы ---

    async def _send(self, message):
        await self.transport.send_async(self.transport.framer.encode(message))

    async def _wait(self, call, timeout):
        stopwatch = self.ctx.kernel_create_stopwatch_atomic(timeout)
        try:
            arrived = await stopwatch.wait_async(call.waiter, sanity=self._sane)
        except BaseException:
            await self._abandon(call, 'запрос отменён клиентом')
            raise
        if not arrived:
            await self._abandon(call, 'клиент не дождался ответа')
            raise CallTimeoutError(f'сервер {self.server.name!r} не ответил на {call.method} за {timeout} с')
        return call.result()

    async def _abandon(self, call, reason):
        """Бросить ожидание: снять запрос с учёта и сказать серверу (кроме `initialize` — его отменять спека
        запрещает). Канал уже мёртв — сказать некому."""
        notice = self.session.cancel(call, reason)
        if notice is None or call.method == wire_session.INITIALIZE or self.failure is not None:
            return
        try:
            await self._send(notice)
        except TransportClosedError:
            pass                                    # сервер умер, пока отменяли: отменять нечего

    async def request_async(self, method, params=None, *, timeout=None):
        """Запрос серверу → `result`. Ответ-ошибка — `RemoteError`; смерть сервера — `ServerDownError`; срок вышел —
        `CallTimeoutError` (`timeout=None` — ждать без срока: срок ставит таймаут тула ядра)."""
        if self.failure is not None:
            raise ServerDownError(self.failure)
        message, call = self.session.request(method, params, waiter=AsyncManualResetEvent('mcp_tools.reply'))
        try:
            await self._send(message)
        except TransportClosedError:
            self.session.cancel(call)
            raise
        try:
            return await self._wait(call, timeout)
        except mcpwire.SessionError:
            if self.failure is not None:
                raise ServerDownError(self.failure) from None
            raise

    # --- входящее ---

    async def inhibit_async(self, kind):
        """Пауза ингибитора перед обработкой запроса вида `kind`; смерть соединения её прерывает."""
        await pause_async(self.ctx, self.inhibitor.pause(kind), self.dead, lambda: self.ctx.is_alive)

    async def _on_items(self, items):
        """Принятые кадры → обработка по одному; после уведомления сверх бесплатного числа — пауза ингибитора до
        следующего кадра (насос транспорта ждёт этот вызов — сервер упирается в свой канал)."""
        for item in items:
            if isinstance(item, framing.BadFrame):
                self.bad_frames += 1
                if self.bad_frames == 1:
                    self.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.bad_frame',
                                                  f'сервер MCP {self.server.name!r} пишет в канал не протокол '
                                                  f'(код {item.code}: {item.reason}); такие строки пропускаются')
                continue
            pause = self._dispatch(self.session.receive(item))
            if pause:
                await pause_async(self.ctx, pause, self.dead, lambda: self.ctx.is_alive)

    def _dispatch(self, event):
        if isinstance(event, wire_session.Reply):
            event.call.waiter.set()
        elif isinstance(event, wire_session.PeerRequest):
            self.ctx.kernel_spawn_task_non_atomic(self._answer, event.request,
                                                  name=f'mcp: ответ серверу {self.server.name}')
        elif isinstance(event, wire_session.PeerNotification):
            handler = self.notifications.get(event.notification.method)
            if handler is not None:
                handler(self, event.notification)
            return self.inhibitor.pause(limits.NOTIFICATION)
        return 0.0

    async def _answer(self, request):
        """Запрос сервера: лимиты вида `request`, затем обработчик метода (`ping` — сам); нет обработчика — «метод не
        поддерживается»; отказ обработчика — ответ-ошибка с его кодом."""
        try:
            await self.inhibit_async(limits.REQUEST)
            self.limiter.check(limits.REQUEST)
            handler = self.requests.get(request.method)
            if request.method == wire_session.PING:
                reply = self.session.answer(request, {})
            elif handler is None:
                reply = self.session.unknown_method(request)
            else:
                reply = self.session.answer(request, await handler(self, request))
        except limits.Refused as refused:
            reply = self.session.fail(request, INTERNAL_ERROR, refused.reason)
        except RequestRefused as refused:
            reply = self.session.fail(request, refused.code, refused.message)
        if reply is not None and self.failure is None:
            try:
                await self._send(reply)
            except TransportClosedError:
                pass                                # сервер умер, не дождавшись ответа: отвечать некому

    def _on_closed(self, reason):
        if self.failure is not None:
            return
        details = self.transport.failure_details()
        self.failure = reason
        self.details = details
        calls = self.session.fail_all(f'сервер MCP {self.server.name!r} упал: {reason}')
        for call in calls:
            call.waiter.set()
        self.dead.set()
        # Ждал вызов тула — оператору скажет он сам (отказ тела с кодом `mcp_tools.server_down`): одно падение — одно
        # оповещение на вызов, не два. Никто не ждал — сказать некому, кроме соединения.
        if not any(call.method == wire_tools.TOOLS_CALL for call in calls):
            self.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.server_down',
                                          f'сервер MCP {self.server.name!r} упал: {reason}')
        self.ctx.kernel_spawn_task_non_atomic(self.transport.close_async,
                                              name=f'mcp: уборка сервера {self.server.name}')

    async def notify_async(self, method, params=None):
        """Уведомление серверу (`notifications/roots/list_changed` и подобные); канал мёртв — сказать некому."""
        if self.failure is not None or self.session.state != self.session.READY:
            return None
        try:
            await self._send(self.session.notify(method, params))
        except TransportClosedError:
            return None
        return None

    def _kill(self, reason):
        """Лимиты велели остановить сервер: канал закрывается как при падении, процесс снимается."""
        self.ctx.kernel_spawn_task_non_atomic(self._kill_async, reason, name=f'mcp: остановка сервера {self.server.name}')

    async def _kill_async(self, reason):
        if self.failure is None:
            self._on_closed(reason)

    # --- конец ---

    async def close_async(self):
        """Штатная остановка: ждущие получают «сервер остановлен», процесс — вежливую остановку."""
        if self.failure is None:
            self.failure = 'сервер остановлен модулем'
            self.details = ''
            for call in self.session.fail_all(self.failure):
                call.waiter.set()
            self.dead.set()
        try:
            await self.transport.close_async()
        except ClockWaitAbandonedError:
            pass                                    # ядро или модуль уходят: прибирать дальше некому
