# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`GuiServer` — бекенд одного исполнения `launch_gui` (арх gui, справочный блок «Структура кода»; ТЗ gui §5.3).
Тело тула — тонкая обвязка: `start` → ссылка → `serve` до отмены → `stop` в `finally`.

Конкурентность — дети тела тула (`asyncio.TaskGroup` внутри `serve`): дети наследуют контекст действия тела — кадр
тула и скоуп актов, — поэтому акты `net` идут от имени GUI-активности; отмена тела отменяет всех. Фоновых задач модуля
для сервера нет. Цикл приёма — единственный читатель приёма `net`: новый запрос он отдаёт задаче-обработчику, порцию
тела — запросу, которому она принадлежит (`Request.feed`).

Разделяемое состояние — коллекции слоя 006 (`ConcurrentDict`). Несколько исполнений в процессе — разные серверы,
разные порты, у каждого своё."""
import asyncio

from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from sync.async_floor import AsyncManualResetEvent
from sync.collections_concurrent import ConcurrentDict

from modules.gui.server.auth import TokenGate
from modules.gui.server.request import Request
from modules.gui.server.routes import Routes
from modules.gui.server.static import StaticFiles
from modules.gui.server.transport import Transport


class GuiServer:
    def __init__(self, ctx, config, settings):
        self._ctx = ctx
        self.config = config
        self._settings = settings
        self._timeout = float(settings.stream.write_timeout_s)
        self._transport = Transport(ctx)
        self._listener = None
        self._alive = False
        #: Сервер погашен целиком (слушатель закрыт) — по нему ждёт рестарт обвязки на том же порту.
        self.stopped = AsyncManualResetEvent(name=f'gui-server-stopped:{config.port}')
        #: Запросы, чьё тело ещё приходит порциями: талон сессии → `Request`.
        self._requests = ConcurrentDict(name='gui-requests-with-body')
        self.routes = Routes(self._transport, StaticFiles(ctx, self._transport, self._timeout), TokenGate(ctx, config),
                             settings, self._timeout)

    def is_alive(self):
        return self._alive

    @property
    def scheme(self):
        return 'https' if self.config.tls else 'http'

    async def start(self):
        """Поднять слушатель. Порт занят, нет прав — `OSError` (ответ мира) летит вызывающему."""
        self._listener = await self._transport.listen(self.config, self._timeout)
        self._alive = True
        config = self.config
        self._ctx.kernel_notify_atomic(SEVERITY_INFO, 'gui.started',
                                       {'bind': config.bind, 'port': config.port, 'tls': config.tls})
        if not config.loopback and not config.tls:
            self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.insecure_bind',
                                           {'bind': config.bind, 'port': config.port})

    async def serve(self):
        """Принимать запросы, пока слушатель жив и тело не отменено."""
        iterator = await self._transport.accept_begin(self._listener)
        try:
            async with asyncio.TaskGroup() as group:
                while True:
                    item = await self._transport.accept_next(iterator)
                    if item.get('done'):
                        break
                    if 'method' not in item:                       # порция тела уже принятого запроса
                        found, request = self._requests.try_get(item['session'])
                        if found:
                            request.feed(item)
                        continue
                    request = Request(item, self.is_alive)
                    if request.more:
                        self._requests.set(request.session, request)
                    group.create_task(self._handle(request), name=f'gui-request:{request.method} {request.path}')
        finally:
            self._alive = False
            for request in self._requests.values_snapshot():
                request.stop()
            await self._transport.accept_finish(iterator)

    async def _handle(self, request):
        try:
            await self.routes.dispatch(request)
        except ConnectionError:
            pass            # браузер ушёл — штатно: сессию просто забываем (ответ сессии net 23.10)
        except TimeoutError:
            pass            # срок записи вышел — net закрыл сессию сам; браузер переспросит
        finally:
            self._requests.try_remove(request.session)

    async def stop(self):
        """Закрыть слушатель (net закрыл бы его и сам за умершим тулом — закрываем явно)."""
        self._alive = False
        try:
            if self._listener is not None:
                listener, self._listener = self._listener, None
                await self._transport.close(listener)
                config = self.config
                self._ctx.kernel_notify_atomic(SEVERITY_INFO, 'gui.stopped',
                                               {'bind': config.bind, 'port': config.port, 'tls': config.tls})
        finally:
            self.stopped.set()
