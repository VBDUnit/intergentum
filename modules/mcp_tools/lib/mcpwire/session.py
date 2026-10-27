# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сессия MCP без ввода-вывода: учёт запросов по id, разбор входящего, отмена, рукопожатие клиента.

`Session` — общая база обеих сторон. Исходящий запрос — `request(метод, параметры)` → пара (сообщение для отправки,
`PendingCall`); как ждать ответа — дело вызывающего: у вызова есть слот `waiter` под его средство ожидания, либа его не
трогает. Входящее — `receive(сообщение)` → событие: `Reply` (ответ на наш запрос, вызов снят с учёта), `StrayReply`
(ответ на то, чего мы не спрашивали или уже отменили), `PeerRequest`, `PeerNotification`, `PeerCancelled` (собеседник
отменил свой запрос к нам). Ответить на запрос собеседника — `answer` / `fail`.

`ClientSession` — сторона клиента: `initialize` → `complete_initialize(ответ)` → уведомление `initialized` → `ready`.
До готовности наружу уходят только `initialize` и `ping` (спека «Lifecycle»: прочее — после рукопожатия). Сторона
сервера (`ServerSession`) появится у модуля `mcp_server` наследником той же базы.

Реестры обработчиков (`HandlerRegistry`) — по имени метода: запросы сервера к клиенту (`ping`, `roots/list`,
`sampling/createMessage`, позже `elicitation/create`) и уведомления (`notifications/progress`, `…/message`,
`…/tools/list_changed`, …). Обработчики пишет модуль: либа хранит и находит, исполнять — вызывающему.

Объект сессии замков не держит: вызывающий зовёт его из одного цикла событий (и не держит `await` между `request` и
отправкой его сообщения — иначе ответ мог бы прийти раньше, чем запрос ушёл, и это законно: учёт уже стоит).
"""
from .errors import METHOD_NOT_FOUND, RemoteError, SessionError, VersionError
from .jsonrpc import ErrorResponse, Notification, Request, Response
from .versions import accept

CANCELLED = 'notifications/cancelled'
INITIALIZED = 'notifications/initialized'
INITIALIZE = 'initialize'
PING = 'ping'
#: Потолок ожидающих ответа запросов по умолчанию: тысяча одновременных вызовов одного сервера — далеко за любым
#: агентным сценарием, а сервер, который не отвечает вовсе, не съест память учётом.
DEFAULT_MAX_PENDING = 1000


class PendingCall:
    """Наш запрос, ждущий ответа. `waiter` — слот вызывающего; `reply` — пришедший ответ (`Response` /
    `ErrorResponse`) или `None`; `failure` — причина снятия без ответа (обрыв, отмена)."""

    __slots__ = ('id', 'method', 'params', 'waiter', 'reply', 'failure')

    def __init__(self, id, method, params, waiter):
        self.id = id
        self.method = method
        self.params = params
        self.waiter = waiter
        self.reply = None
        self.failure = None

    @property
    def done(self):
        return self.reply is not None or self.failure is not None

    def result(self):
        """Итог: `result` ответа; ответ-ошибка — `RemoteError`; снятие без ответа — `SessionError` с причиной."""
        if self.failure is not None:
            raise SessionError(self.failure)
        if self.reply is None:
            raise SessionError(f'ответа на {self.method} ещё нет')
        if isinstance(self.reply, ErrorResponse):
            raise RemoteError(self.reply.code, self.reply.message, self.reply.data)
        return self.reply.result

    def __repr__(self):
        return f'PendingCall({self.id!r}, {self.method!r})'


class Reply:
    __slots__ = ('call', 'message')

    def __init__(self, call, message):
        self.call = call
        self.message = message


class StrayReply:
    __slots__ = ('message',)

    def __init__(self, message):
        self.message = message


class PeerRequest:
    __slots__ = ('request',)

    def __init__(self, request):
        self.request = request


class PeerNotification:
    __slots__ = ('notification',)

    def __init__(self, notification):
        self.notification = notification


class PeerCancelled:
    """Собеседник отменил свой запрос `request_id`; `known` — был ли он у нас в работе (отменённый ответа не ждёт)."""

    __slots__ = ('request_id', 'reason', 'known')

    def __init__(self, request_id, reason, known):
        self.request_id = request_id
        self.reason = reason
        self.known = known


class Session:
    """База сессии. `max_pending` — потолок одновременно ждущих наших запросов (сверх — `SessionError`)."""

    def __init__(self, *, max_pending=DEFAULT_MAX_PENDING):
        self.max_pending = max_pending
        self._next_id = 0
        self._pending = {}
        self._incoming = {}

    @property
    def pending(self):
        return len(self._pending)

    def pending_calls(self):
        return tuple(self._pending.values())

    def _check_send(self, method):
        return None

    def request(self, method, params=None, *, waiter=None):
        self._check_send(method)
        if len(self._pending) >= self.max_pending:
            raise SessionError(f'ждут ответа уже {len(self._pending)} запросов (потолок {self.max_pending})')
        self._next_id += 1
        call = PendingCall(self._next_id, method, params, waiter)
        self._pending[call.id] = call
        return Request(call.id, method, params), call

    def notify(self, method, params=None):
        self._check_send(method)
        return Notification(method, params)

    def cancel(self, call, reason=None):
        """Отменить свой запрос: снять с учёта и отдать уведомление `notifications/cancelled` (ответ, если придёт,
        станет `StrayReply`). Уже завершённый — `None`: отменять нечего."""
        if self._pending.pop(call.id, None) is None:
            return None
        call.failure = reason or 'запрос отменён'
        params = {'requestId': call.id}
        if reason:
            params['reason'] = reason
        return Notification(CANCELLED, params)

    def fail_all(self, reason):
        """Канал умер: снять все ждущие запросы с причиной → кортеж снятых."""
        calls = tuple(self._pending.values())
        self._pending.clear()
        for call in calls:
            call.failure = reason
        self._incoming.clear()
        return calls

    def receive(self, message):
        if isinstance(message, (Response, ErrorResponse)):
            call = self._pending.pop(message.id, None) if message.id is not None else None
            if call is None:
                return StrayReply(message)
            call.reply = message
            return Reply(call, message)
        if isinstance(message, Request):
            self._incoming[message.id] = message
            return PeerRequest(message)
        if message.method == CANCELLED:
            params = message.params or {}
            request_id = params.get('requestId')
            known = self._incoming.pop(request_id, None) is not None if request_id is not None else False
            reason = params.get('reason')
            return PeerCancelled(request_id, reason if isinstance(reason, str) else None, known)
        return PeerNotification(message)

    def answer(self, request, result):
        """Ответ на запрос собеседника; отменённый собеседником — `None` (спека: на отменённое не отвечают)."""
        if self._incoming.pop(request.id, None) is None:
            return None
        return Response(request.id, result)

    def fail(self, request, code, message, data=None):
        if self._incoming.pop(request.id, None) is None:
            return None
        return ErrorResponse(request.id, code, message, data)

    def unknown_method(self, request):
        return self.fail(request, METHOD_NOT_FOUND, f'метод {request.method!r} не поддерживается')


class ServerInfo:
    """Итог рукопожатия: договорённая версия, сведения сервера о себе, его возможности, наставления; `result` —
    ответ целиком, `request_id` — id нашего `initialize`."""

    __slots__ = ('version', 'name', 'server_version', 'title', 'capabilities', 'instructions', 'result', 'request_id')

    def __init__(self, version, result, request_id):
        info = result.get('serverInfo') if isinstance(result.get('serverInfo'), dict) else {}
        capabilities = result.get('capabilities')
        instructions = result.get('instructions')
        self.version = version
        self.name = info.get('name') if isinstance(info.get('name'), str) else ''
        self.server_version = info.get('version') if isinstance(info.get('version'), str) else ''
        self.title = info.get('title') if isinstance(info.get('title'), str) else None
        self.capabilities = capabilities if isinstance(capabilities, dict) else {}
        self.instructions = instructions if isinstance(instructions, str) else None
        self.result = result
        self.request_id = request_id

    def supports(self, feature, flag=None):
        """Объявил ли сервер возможность (`tools`, `resources`, `prompts`, `logging`), а с `flag` — её признак
        (`listChanged`, `subscribe`)."""
        section = self.capabilities.get(feature)
        if not isinstance(section, dict):
            return False
        return True if flag is None else section.get(flag) is True


def client_capabilities(*, roots=False, roots_list_changed=False, sampling=False, elicitation=False):
    """Возможности клиента для `initialize`: что из обратной связи модуль готов обслуживать."""
    out = {}
    if roots:
        out['roots'] = {'listChanged': True} if roots_list_changed else {}
    if sampling:
        out['sampling'] = {}
    if elicitation:
        out['elicitation'] = {}
    return out


class ClientSession(Session):
    NEW = 'new'
    INITIALIZING = 'initializing'
    READY = 'ready'

    def __init__(self, *, versions, **options):
        super().__init__(**options)
        if not versions:
            raise VersionError('клиенту нужна хотя бы одна версия протокола')
        self.versions = tuple(versions)
        self.state = self.NEW
        self.server = None
        self._initialize = None

    @property
    def version(self):
        return self.server.version if self.server is not None else None

    def _check_send(self, method):
        if self.state != self.READY and method not in (INITIALIZE, PING, CANCELLED, INITIALIZED):
            raise SessionError(f'{method}: сессия не готова (состояние {self.state}), сначала рукопожатие')

    def initialize(self, client_info, capabilities, *, waiter=None):
        if self.state != self.NEW:
            raise SessionError(f'initialize повторно (состояние {self.state})')
        params = {'protocolVersion': self.versions[0].date, 'capabilities': capabilities, 'clientInfo': client_info}
        message, call = self.request(INITIALIZE, params, waiter=waiter)
        self.state = self.INITIALIZING
        self._initialize = call
        return message, call

    def complete_initialize(self):
        """Ответ на `initialize` пришёл (вызов завершён) → (`ServerInfo`, уведомление `initialized` к отправке).
        Ошибка сервера — `RemoteError`; чужая версия — `VersionError`; кривой ответ — `SessionError`."""
        call = self._initialize
        if call is None or not call.done:
            raise SessionError('ответа на initialize ещё нет')
        result = call.result()
        if not isinstance(result, dict) or not isinstance(result.get('protocolVersion'), str):
            raise SessionError('ответ initialize без protocolVersion')
        version = accept(result['protocolVersion'], self.versions)
        self.server = ServerInfo(version, result, call.id)
        self.state = self.READY
        return self.server, Notification(INITIALIZED)


class HandlerRegistry:
    """Реестр обработчиков по имени метода. Обработчик — любой объект вызывающего; либа их не исполняет."""

    def __init__(self):
        self._handlers = {}

    def register(self, method, handler):
        if not isinstance(method, str) or not method:
            raise SessionError('метод обработчика — непустая строка')
        if method in self._handlers:
            raise SessionError(f'обработчик {method!r} уже есть')
        self._handlers[method] = handler

    def get(self, method):
        return self._handlers.get(method)

    def methods(self):
        return tuple(self._handlers)
