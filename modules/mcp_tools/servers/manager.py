# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер серверов модуля (арх «Менеджер серверов — McpServerManager»): записи серверов из конфигов, подъём,
рукопожатие и опрос, синхронизация аватаров со сведениями сервера, остановка.

Запись на сервер — конфиг, файл, из которого он пришёл, состояние (`DOWN` / `STARTING` / `READY` / `FAILED`),
живое соединение и задача подъёма. Подъём — задача модуля (не тело тула): регистрация и правка аватаров идут от имени
модуля, а отмена вызова агента не обрывает подъём на полпути. Одновременные вызовы мёртвого сервера ждут одну и ту же
задачу подъёма: проверка «подъём уже идёт» и постановка — без `await` между ними, в одном цикле событий.

Старт системы (`start_all_async`): все включённые серверы поднимаются параллельно, а аватары регистрируются по очереди
в порядке конфигов — так имя тула достаётся файлу (и серверу) ближе к началу списка, «кто первый встал, того и тапки»,
не тому, кто быстрее поднялся. Подъём после смерти (вызов аватара мёртвого сервера) синхронизирует аватары сам.
"""
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.clock import ClockWaitAbandonedError
from kernel.tools import ToolChanges, ToolNotFoundError
from modules.mcp_tools.avatars import building
from modules.mcp_tools.lib import mcpwire
from modules.mcp_tools.servers.connection import ServerConnection
from modules.mcp_tools.transports import TRANSPORTS
from sync.collections_rw import ReadWriteDict

DOWN = 'down'
STARTING = 'starting'
READY = 'ready'
FAILED = 'failed'


class ServerUnavailableError(ConnectionError):
    """Сервер не поднялся или поднять его модуль не может: ответ внешнего мира, текст — для агента."""


class ServerRecord:
    __slots__ = ('config', 'file', 'state', 'connection', 'lifting', 'failure', 'resyncing', 'resync_again')

    def __init__(self, config, file):
        self.config = config
        self.file = file
        self.state = DOWN
        self.connection = None
        self.lifting = None
        self.failure = None
        self.resyncing = False
        self.resync_again = False

    @property
    def liftable(self):
        transport = TRANSPORTS.get(self.config.transport)
        return transport is not None and transport.liftable


class McpServerManager:
    def __init__(self, ctx, settings, register, notify_text):
        self.ctx = ctx
        self.settings = settings
        self._register = register
        self._text = notify_text
        self.records = ReadWriteDict('mcp_tools.servers')
        self.avatars = ReadWriteDict('mcp_tools.avatars')
        self.order = ()

    def _sane(self):
        return self.ctx.is_alive

    # --- конфиги ---

    def configure(self, entries):
        """Записи серверов в порядке конфигов: пары (файл, `ServerConfig`). Имя сервера, уже пришедшее из файла выше
        по списку, — ошибка конфига: настройки модуля адресуют серверы по имени, и двух одноимённых не различить."""
        order = []
        for file, config in entries:
            known, earlier = self.records.try_get(config.name)
            if known:
                self.ctx.kernel_notify_atomic(SEVERITY_ERROR, 'mcp_tools.config_error',
                                              f'{file}: сервер {config.name!r} уже описан в файле {earlier.file} — '
                                              f'запись пропущена')
                continue
            self.records.set(config.name, ServerRecord(config, file))
            order.append(config.name)
        self.order = tuple(order)

    def enabled(self):
        return tuple(record for record in (self.record(name) for name in self.order)
                     if record is not None and not record.config.disabled)

    def record(self, name):
        return self.records.try_get(name)[1]

    def avatar(self, name):
        return self.avatars.try_get(name.casefold())[1] if isinstance(name, str) else None

    # --- подъём ---

    async def start_all_async(self):
        """Подъём всех включённых серверов при старте системы (на паузе мира — после её снятия: подъём — инициатива,
        арх §8б). Модуль выгружается посреди подъёма — дожидаться некому."""
        await self.ctx.kernel_wait_world_resumed_async()
        handles = [(record, self._begin_lift(record, sync=False)) for record in self.enabled()]
        try:
            for record, handle in handles:
                connection, _ = await handle.result_async(self._sane)
                if connection is not None:
                    self._sync(record, connection)
        except ClockWaitAbandonedError:
            return None
        return None

    def _begin_lift(self, record, *, sync):
        if record.lifting is None:
            record.state = STARTING
            record.lifting = self.ctx.kernel_spawn_task_non_atomic(self._lift_async, record, sync, awaited=True,
                                                                   name=f'mcp: подъём сервера {record.config.name}')
        return record.lifting

    async def _lift_async(self, record, sync):
        """Поднять сервер → (соединение, `None`) или (`None`, причина). Прежнее соединение прибирается первым."""
        try:
            previous, record.connection = record.connection, None
            if previous is not None:
                await previous.close_async()
            connection = None
            try:
                connection = self._connection(record)
                await connection.start_async()
            except (OSError, mcpwire.McpWireError, mcpwire.RemoteError) as error:
                reason = str(error) or type(error).__name__
                details = connection.transport.failure_details() if connection is not None else ''
                record.state, record.failure = FAILED, self._text('server_start_failed', server=record.config.name,
                                                                  reason=reason) + (
                    '\n' + self._text('stderr', tail=details) if details else '')
                self.ctx.kernel_notify_atomic(SEVERITY_ERROR, 'mcp_tools.server_start_failed',
                                              f'сервер MCP {record.config.name!r} не поднялся: {type(error).__name__}')
                if connection is not None:
                    await connection.close_async()
                return None, record.failure
            record.connection, record.state, record.failure = connection, READY, None
            if sync:
                self._sync(record, connection)
            return connection, None
        finally:
            record.lifting = None

    def _connection(self, record):
        """Соединение с обработчиками обратной связи: прогресс — всегда; запросы к модели — если в системе есть
        инференс (тогда же возможность `sampling` объявляется серверу)."""
        from modules.mcp_tools.feedback import progress, roots, sampling
        from modules.mcp_tools.lib.mcpwire import session as wire_session, tools as wire_tools
        can_sample = sampling.inference_available(self.ctx)
        connection = ServerConnection(self.ctx, record.config, self.settings, wire_session.client_capabilities(
            roots=True, roots_list_changed=True, sampling=can_sample))
        connection.notifications.register(wire_tools.PROGRESS, progress.on_progress)
        connection.notifications.register(wire_tools.LOG_MESSAGE, progress.on_log)
        for method in (wire_tools.TOOLS_LIST_CHANGED, wire_tools.RESOURCES_LIST_CHANGED,
                       wire_tools.PROMPTS_LIST_CHANGED):
            connection.notifications.register(method, self._on_list_changed)
        connection.requests.register(wire_tools.ROOTS_LIST, roots.on_list_roots)
        if can_sample:
            connection.requests.register(wire_tools.SAMPLING_CREATE, sampling.on_create_message)
        return connection

    def resync(self, record, connection):
        """Пересинхронизация аватаров живого сервера задачей модуля (правка настроек, «список изменился»)."""
        if record.resyncing:
            record.resync_again = True
            return None
        record.resyncing = True
        self.ctx.kernel_spawn_task_non_atomic(self._resync_async, record, connection,
                                              name=f'mcp: пересинхронизация {connection.server.name}')
        return None

    def _on_list_changed(self, connection, notification):
        """Сервер сказал, что его тулы (ресурсы, промпты) изменились: пересинхронизация аватаров задачей модуля;
        уведомления, пришедшие во время пересинхронизации, сливаются в одну следующую."""
        record = self.record(connection.server.name)
        if record is None or record.connection is not connection:
            return None
        connection.stale = True
        return self.resync(record, connection)

    async def _resync_async(self, record, connection):
        try:
            while True:
                record.resync_again = False
                await self.ctx.kernel_wait_world_resumed_async()
                if record.connection is not connection or not connection.alive():
                    return None
                try:
                    if connection.stale:
                        connection.stale = False
                        await connection.refresh_async()
                except (OSError, mcpwire.McpWireError, mcpwire.RemoteError) as error:
                    self.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.list_failed',
                                                  f'сервер MCP {record.config.name!r}: пересинхронизация не удалась '
                                                  f'({type(error).__name__})')
                    return None
                self._sync(record, connection)
                if not record.resync_again:
                    return None
        finally:
            record.resyncing = False

    async def ensure_ready_async(self, record):
        """Живое соединение сервера. Мёртвый и поднимаемый — подъём (общий для одновременных вызовов) и
        синхронизация аватаров; не поднимаемый или не поднялся — `ServerUnavailableError` с текстом для агента."""
        connection = record.connection
        if connection is not None and connection.alive():
            return connection
        if connection is not None and not record.liftable:
            raise ServerUnavailableError(self._text('server_not_liftable', server=record.config.name,
                                                    reason=connection.failure or ''))
        connection, failure = await self._begin_lift(record, sync=True).result_async(self._sane)
        if connection is None:
            raise ServerUnavailableError(failure)
        return connection

    # --- аватары ---

    def _sync(self, record, connection):
        """Аватары сервера ← сведения последнего опроса: новые — регистрация (шаг `main.py`), изменённые —
        `kernel_update_tool_atomic` (работающие вызовы доживают со старой регистрацией), пропавшие — асинхронное
        удаление (ждёт живые вызовы)."""
        plans, refused = building.plans(record, connection, self.settings)
        for mcp_name, reason in refused:
            self.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.tool_skipped',
                                          f'сервер MCP {record.config.name!r}, тул {mcp_name!r}: {reason}')
        timeout = self.settings.tools.timeout_sec
        current = {avatar.plan.mcp_name: avatar for avatar in self.avatars.values_snapshot()
                   if avatar.plan.server == record.config.name}
        for plan in plans:
            existing = current.pop(plan.mcp_name, None)
            if existing is not None:
                registration = plan.registration(existing.name, timeout)
                if registration != existing.registration:
                    self.ctx.kernel_update_tool_atomic(existing.name, ToolChanges(
                        description=plan.description, arguments=plan.arguments, meta=plan.meta(existing.name),
                        group=plan.group, required=plan.required, default_timeout=timeout))
                self.avatars.set(existing.key, building.Avatar(existing.name, plan, registration))
                continue
            name = self._register(plan)
            if name is not None:
                avatar = building.Avatar(name, plan, plan.registration(name, timeout))
                self.avatars.set(avatar.key, avatar)
        for gone in current.values():
            self.avatars.try_remove(gone.key)
            self.ctx.kernel_spawn_task_non_atomic(self._delete_async, gone.name,
                                                  name=f'mcp: снятие аватара {gone.name}')

    async def _delete_async(self, name):
        """Снять аватар пропавшего MCP-тула: асинхронное удаление дожидается живых вызовов. Тула уже нет (снят
        выгрузкой) — снимать нечего."""
        try:
            await self.ctx.kernel_delete_tool_async(name)
        except ToolNotFoundError:
            return None
        return None

    async def roots_changed_async(self):
        """Корневые папки изменились: каждому живому серверу — `notifications/roots/list_changed`."""
        from modules.mcp_tools.lib.mcpwire import tools as wire_tools
        for name in self.order:
            record = self.record(name)
            connection = record.connection if record is not None else None
            if connection is not None and connection.alive():
                await connection.notify_async(wire_tools.ROOTS_LIST_CHANGED)
        return None

    # --- остановка ---

    async def shutdown_async(self):
        for name in reversed(self.order):
            record = self.record(name)
            connection = record.connection if record is not None else None
            if connection is not None:
                record.connection, record.state = None, DOWN
                await connection.close_async()
        return None
