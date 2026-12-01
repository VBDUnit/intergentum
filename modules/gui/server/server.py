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

from kernel.activities.errors import ActivityNotFoundError
from kernel.acts.errors import TalonError
from kernel.modules.errors import ModuleContextDeadError
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from sync.async_floor import AsyncManualResetEvent
from sync.collections_concurrent import ConcurrentDict

from modules.gui import state, texts
from modules.gui.server import channel
from modules.gui.contributions.contracts import Contracts
from modules.gui.handlers import links
from modules.gui.public import viewers
from modules.gui.server import custom_tabs, files_io, files_menu, files_tree, reveal, role_titles, tab_downloads, tool_views
from modules.gui.server import links_io, view_sources, world_pause
from modules.gui.server.stop import StopIntent
from modules.gui.server.actions import ToolIntents
from modules.gui.server.calls import Calls
from modules.gui.server.clock import ClockIntents
from modules.gui.server.auth import TokenGate
from modules.gui.server.commands import Commands
from modules.gui.server.live import LiveRoutes
from modules.gui.server.incoming_attachments import IncomingAttachments
from modules.gui.server.reach import Reach
from modules.gui.server.settings_window import SettingsWindow
from modules.gui.server.request import Request
from modules.gui.server.routes import Routes
from modules.gui.server.static import StaticFiles
from modules.gui.server.stream import Broadcaster
from modules.gui.server.transport import Transport
from modules.gui.server.uploads import Uploads
from modules.gui.server.tool_views import ViewSourceRoutes
from modules.gui.server.viewers import ViewerRoutes
from modules.gui.server.windows import Windows
from modules.gui.server.zone import ZoneResidents

#: Класс доклада о поломке обработки запроса (ответ архитектора на В14): это код тела тула `launch_gui`.
REQUEST_ERROR_KIND = 'tool_body_error'


def look_of(settings):
    """Вид окна из настроек модуля (`hello.look` и уведомление `look`, `protocol.md` §6): размер нод при рождении и
    настройки холста. Одно место для подключения и для правки настроек на ходу."""
    return {'agent_size': [settings.nodes.agent_w, settings.nodes.agent_h],
            'tool_size': [settings.nodes.tool_w, settings.nodes.tool_h],
            'nav_hint': settings.canvas.nav_hint,
            'link_len_mul': settings.canvas.link_len_mul,
            'clock': vars(settings.clock).copy()}


class GuiServer:
    def __init__(self, ctx, config, settings, activity_id, room_id):
        self._ctx = ctx
        self.config = config
        self.activity_id = activity_id
        self.room_id = room_id
        self._settings = settings
        self._timeout = float(settings.stream.write_timeout_s)
        self._transport = Transport(ctx)
        self._listener = None
        self._alive = False
        self._group = None
        #: Результат остановки готов. Состояние слушателя проверяется отдельно.
        self.stopped = AsyncManualResetEvent(name=f'gui-server-stopped:{config.port}')
        #: Запросы, чьё тело ещё приходит порциями: талон сессии → `Request`.
        self._requests = ConcurrentDict(name='gui-requests-with-body')
        self.static = StaticFiles(ctx, self._transport, self._timeout)
        self.routes = Routes(self._transport, self.static, TokenGate(ctx, config), settings, self._timeout)
        self.calls = Calls(ctx, activity_id, self.is_alive)
        self.attachments = IncomingAttachments(ctx, activity_id, self.is_alive, settings)
        self.uploads = Uploads(ctx, self, settings)
        self.broadcaster = Broadcaster(ctx, room_id, settings, self.is_alive, on_tick=self._on_tick)
        LiveRoutes(ctx, self._transport, self.broadcaster, settings, self._timeout, self.hello,
                   self.connected).register(self.routes)
        self.commands = Commands(self._transport, self.broadcaster, self._timeout)
        self.commands.register(self.routes)
        contracts = Contracts(ctx, self)
        contracts.register(self.commands)
        tool_intents = ToolIntents(ctx, self, contracts)
        tool_intents.register(self.commands)
        links_io.LinkIntents(ctx, self, contracts, tool_intents).register(self.commands)
        self.view_sources = view_sources.ViewSources(ctx, self, tool_intents)
        self.view_sources.register(self.commands)
        from modules.gui.server.content_detection import ContentDetection
        self.content_detection = ContentDetection(ctx, self, settings.content)
        self.content_detection.register(self.commands)
        from modules.gui.server.preview_budget import PreviewBudget
        self.preview_budget = PreviewBudget(ctx, self, settings.content)
        self.preview_budget.register(self.commands)
        from modules.gui.server.content_body import ContentBody, PREFIX as CONTENT_BODY_PREFIX
        self.routes.api_prefixes.append(('GET', CONTENT_BODY_PREFIX, ContentBody(self).get))
        self.uploads.register(self.commands)
        self.zone = ZoneResidents(ctx, self)
        self.reach = Reach(ctx, self, contracts)
        self.reach.register(self.commands)
        SettingsWindow(ctx, self).register(self.commands)
        self.viewer_routes = ViewerRoutes(ctx, self, self._transport, self.static, settings, self._timeout)
        self.viewer_routes.register(self.routes)
        ViewSourceRoutes(ctx, self._transport, self.static, self._timeout).register(self.routes)
        ViewSourceRoutes(ctx, self._transport, self.static, self._timeout, custom_tabs.PREFIX,
                         custom_tabs.tab_by_id).register(self.routes)
        self.windows = Windows(ctx, self, contracts)
        self.windows.register(self.commands, self.routes)
        StopIntent(ctx, contracts, self.windows).register(self.commands)
        self.downloads = tab_downloads.TabDownloads(ctx, self, contracts)
        self.downloads.register(self.routes)
        custom_tabs.CustomTabIntents(ctx, self, contracts).register(self.commands)
        files_tree.FilesTreeIntents(ctx, self, contracts).register(self.commands)
        files_menu.FilesMenuIntents(ctx, self, contracts).register(self.commands)
        files_io.FilesIoIntents(ctx, self).register(self.commands)
        world_pause.WorldPauseIntents(ctx).register(self.commands)
        ClockIntents(ctx).register(self.commands)
        role_titles.RoleTitlesIntents(ctx).register(self.commands)

    def _on_tick(self):
        """Такт трансляции: ловля итогов вызовов и выброс загрузок ушедших окон."""
        self.calls.check()
        self.uploads.sweep()
        self.downloads.sweep()
        self.view_sources.sweep()
        self.preview_budget.sweep()
        self.content_detection.work.request_sweep()
        self.viewer_routes.sweep()
        self.windows.tick()

    async def transport_send(self, session, status, headers, data, more):
        """Порция ответа запроса своим транспортом и сроком отдачи (маршруты вне `Routes`: тела записи)."""
        return await self._transport.send(session, status, headers, data, more, self._timeout)

    async def transport_close(self, session):
        """Оборвать ответ запроса (посреди передачи файла: браузер увидит неудачную загрузку, а не обрезанный файл)."""
        return await self._transport.close(session)

    def is_alive(self):
        return self._alive

    @property
    def port_released(self):
        return self.stopped.is_set() and self._listener is None

    def in_zone(self, room_id):
        """Комната в зоне этого интерфейса: своя комната GUI-активности или вложенная в неё (цепочка комнат вверх).
        Комнаты уже нет или `None` — нет."""
        try:
            while room_id is not None:
                if room_id == self.room_id:
                    return True
                room_id = self._ctx.kernel_get_activity_info_atomic(room_id).room_id
        except ActivityNotFoundError:
            return False
        return False

    def spawn(self, coroutine, name):
        """Работа сервера вне одного запроса (опрос модулей, ответ — уведомлением) — ребёнком тела тула, как всё."""
        if self._group is None:
            coroutine.close()
            raise RuntimeError('сервер интерфейса не принимает запросы — ставить работу некуда')
        return self._group.create_task(coroutine, name=name)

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

    def hello(self, session, position):
        """Личное уведомление нового потока (`protocol.md` §6 `hello`)."""
        settings = state.SETTINGS                          # вид нод — «на ходу»: всегда свежие значения модуля
        from modules.gui.handlers.settings import message_editor_rich
        pending = self._ctx.kernel_config_pending_atomic()
        _, kernel_version = self._ctx.kernel_global_try_get_atomic('kernel_version')
        return {'session': session.id, 'gui': self.activity_id.value, 'room': self.room_id.value, 'user': session.user,
                'position': position, 'kernel_language': texts.language(), 'languages': list(texts.LANGUAGES),
                'language_next': pending.get('kernel_language'), 'kernel_version': kernel_version,
                'look': look_of(settings), 'message_editor_rich': message_editor_rich(self._ctx),
                'content': dict(vars(self.preview_budget.settings), revision=self.content_detection.revision),
                'lan_urls': [], 'qr': None, 'caps': self.reach.snapshot(), 'viewers': viewers.registry_value(),
                'viewer_documents': viewers.document_versions(),
                'tool_views': tool_views.registry_value(), 'custom_tabs': custom_tabs.registry_value(),
                'world_view': self.windows.view_of(session.id),
                'files_reveal': reveal.available(self._ctx, session.address)}

    def agents_in_zone(self):
        """Сколько живых агентов в зоне интерфейса (и во вложенных комнатах; кеш `zone.py`)."""
        return self.zone.agents()

    def connected(self, session, resumed=False):
        """Поток окна подключился: личное `waits` — текущие ожидания зоны (`protocol.md` §6). Переподключилось после
        обрыва (`resumed`) — ещё и всё личное, что могло не дойти, пока потока не было: что окно показывает
        (`world_view`: мир модуля или живой; новому окну это несёт `hello`) и итоги команд-тулов. Окно применяет их по
        состоянию: тот же мир — без изменений, итог уже полученного запроса — мимо."""
        self.broadcaster.send_personal(session, channel.notice(None, 'waits', {'list': links.watch().waits_of(self)}))
        if resumed:
            self.windows.resend_view(session)
            self.broadcaster.replay_results(session)

    async def serve(self):
        """Принимать запросы, пока слушатель жив и тело не отменено."""
        iterator = await self._transport.accept_begin(self._listener)
        try:
            async with asyncio.TaskGroup() as group:
                self._group = group
                group.create_task(self.broadcaster.run_ticker(), name='gui-ticker')
                attachments = group.create_task(self.attachments.run(), name='gui-incoming-attachments')
                while True:
                    item = await self._transport.accept_next(iterator)
                    if item.get('done'):
                        self._alive = False
                        attachments.cancel()
                        self.broadcaster.shutdown()        # дети (тикер, потоки) кончаются — группа не ждёт вечно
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
            self._group = None
            for request in self._requests.values_snapshot():
                request.stop()
            await self._transport.accept_finish(iterator)

    async def _handle(self, request):
        try:
            await self.routes.dispatch(request)
        except asyncio.CancelledError:
            # Иначе net при закрытии слушателя ждёт последнюю порцию начатого ответа (например /api/stream).
            try:
                await self._transport.close(request.session)
            except (ConnectionError, TalonError, ModuleContextDeadError):
                pass  # клиент ушёл, ответ завершён или транспорт убирает ресурсы при выгрузке модулей
            raise
        except ConnectionError:
            pass            # браузер ушёл — штатно: сессию просто забываем (ответ сессии net 23.10)
        except TimeoutError:
            pass            # срок записи вышел — net закрыл сессию сам; браузер переспросит
        except Exception as error:
            # Поломка кода обработки одного запроса не гасит интерфейс (ответ архитектора на В14): доклад ядру —
            # реакцию решает политика ошибок по классу; браузеру — 500 без подробностей, если ответ не начат.
            self._ctx.kernel_report_error_non_atomic(error, REQUEST_ERROR_KIND,
                                                     f'launch_gui: {request.method} {request.path}')
            if not request.started:
                try:
                    await self.routes.respond(request, 500)
                except OSError:
                    pass    # браузер уже ушёл — ответить некому
        finally:
            self._requests.try_remove(request.session)

    async def stop(self):
        """Закрыть слушатель (net закрыл бы его и сам за умершим тулом — закрываем явно)."""
        self._alive = False
        self.attachments.stop()
        self.broadcaster.shutdown()
        try:
            if self._listener is not None:
                await self._transport.close(self._listener)
                self._listener = None
                config = self.config
                self._ctx.kernel_notify_atomic(SEVERITY_INFO, 'gui.stopped',
                                               {'bind': config.bind, 'port': config.port, 'tls': config.tls})
        finally:
            self.stopped.set()
