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
from contextlib import contextmanager
import dataclasses
import os

from kernel.acts import names as act_names
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.clock import ClockWaitAbandonedError
from kernel.tools import ToolChanges, ToolNotFoundError
from modules.mcp_tools import own_settings
from modules.mcp_tools.avatars import building
from modules.mcp_tools.configs import variables
from modules.mcp_tools.feedback import logs
from modules.mcp_tools.lib import mcpwire
from modules.mcp_tools.public.events import catalog_changed
from modules.mcp_tools.schema import tool_limits
from modules.mcp_tools.servers.connection import ServerConnection
from modules.mcp_tools.transports import TRANSPORTS
from modules.mcp_tools.servers.rerun import Rerun
from modules.mcp_tools.servers.status import StatusWriter
from sync.collections_rw import ReadWriteDict
from sync.errors import WaitExhaustedError

#: Набор сущностей найденных клиентов MCP в настройках модуля.
IMPORTS = 'imports'

DOWN = 'down'
STARTING = 'starting'
READY = 'ready'
FAILED = 'failed'


class ServerUnavailableError(ConnectionError):
    """Сервер не поднялся или поднять его модуль не может: ответ внешнего мира, текст — для агента."""


class ServerRecord:
    __slots__ = ('config', 'config_disabled', 'file', 'state', 'connection', 'lifting', 'failure', 'resyncs', 'skill_tools')

    def __init__(self, config, file, config_disabled):
        self.config = config
        self.config_disabled = config_disabled
        self.file = file
        self.state = DOWN
        self.connection = None
        self.lifting = None
        self.failure = None
        self.resyncs = Rerun()
        self.skill_tools = None

    def liftable(self, settings):
        """Поднимать ли сервер после падения или неудачного старта (вопрос В1): политика `[configs].lift.<сервер>`
        (иначе `[configs].lift_default`) — `never` или `when_possible`; «возможно» — если транспорт умеет: локальный
        процесс запускается заново, сетевой сервер — новым подключением и рукопожатием. Политика сервера —
        `[servers.<сервер>].lift` (пусто — общая `[configs].lift_default`)."""
        transport = TRANSPORTS.get(self.config.transport)
        entry = settings.servers.get(self.config.name)
        policy = entry.lift if entry is not None and entry.lift else settings.configs.lift_default
        return transport is not None and transport.liftable and policy != 'never'


class McpServerManager:
    def __init__(self, ctx, settings, register, notify_text):
        self.ctx = ctx
        self.settings = settings
        self._register = register
        self._text = notify_text
        self.records = ReadWriteDict('mcp_tools.servers')
        self.avatars = ReadWriteDict('mcp_tools.avatars')
        self._pending_avatars = ReadWriteDict('mcp_tools.pending_avatars')
        # Версия схемы остаётся здесь до входа в тело или удаления активности.
        self.call_avatars = ReadWriteDict('mcp_tools.call_avatars')
        self.order = ()
        self._reloads = Rerun()
        self.statuses = StatusWriter(self, notify_text)
        #: Импорты чужих клиентов для строки состояния (`status.import_statuses`): причина по непрочитанному файлу
        #: включённого импорта и имена серверов в файле выключенного — путь → значение.
        self.import_errors = {}
        self.import_servers = {}

    def _sane(self):
        return self.ctx.is_alive

    # --- конфиги ---

    def effective(self, config):
        """Запись конфига с тумблером настроек поверх: `[servers.<сервер>].enabled = false` — сервер выключен, как
        если бы в его файле стояло `disabled` (чужой файл модуль не правит)."""
        entry = self.settings.servers.get(config.name)
        if entry is not None and not entry.enabled and not config.disabled:
            return dataclasses.replace(config, disabled=True)
        return config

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
            self.records.set(config.name, ServerRecord(self.effective(config), file, config.disabled))
            order.append(config.name)
        self.order = tuple(order)

    def enabled(self):
        return tuple(record for record in (self.record(name) for name in self.order)
                     if record is not None and not record.config.disabled)

    def record(self, name):
        return self.records.try_get(name)[1]

    def avatar(self, name):
        return self.avatars.try_get(name.casefold())[1] if isinstance(name, str) else None

    @contextmanager
    def registering_avatar(self, name, plan):
        """Передать схему MCP синхронному обработчику успешной регистрации или обновления."""
        key = name.casefold()
        if not self._pending_avatars.try_add(key, plan):
            raise RuntimeError(f'регистрация аватара {name!r} уже идёт')
        try:
            yield
        finally:
            self._pending_avatars.try_remove(key)

    def publish_avatar(self, name):
        """Опубликовать регистрацию и схему вместе, пока ядро держит свой замок."""
        found, plan = self._pending_avatars.try_get(name)
        if found:
            info = self.ctx.kernel_get_tool_info_atomic(name)
            self.avatars.set(info.name, building.Avatar(info, plan))

    def call_binding(self, name):
        avatar = self.avatar(name)
        return (avatar, self.record(avatar.plan.server)) if avatar is not None else None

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
        self.statuses.schedule()
        return None

    async def _watch_death_async(self, connection):
        """Соединение умерло — обновить состояние сервера в настройках."""
        try:
            await connection.dead.wait(lambda: self.ctx.is_alive)
        except WaitExhaustedError:
            return None                 # модуль выгружается: писать некому
        self.statuses.schedule()
        catalog_changed(self.ctx)
        return None

    def _begin_lift(self, record, *, sync):
        if record.lifting is None:
            record.state = STARTING
            record.skill_tools = None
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
                connection = self._connection(await variables.resolve_async(self.ctx, record.config, self.settings))
                await connection.start_async()
                await logs.set_level_async(connection)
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
                self.statuses.schedule()
                return None, record.failure
            record.connection, record.state, record.failure = connection, READY, None
            if sync:
                self._sync(record, connection)
            self.ctx.kernel_spawn_task_non_atomic(self._watch_death_async, connection,
                                                  name=f'mcp: смерть сервера {record.config.name}')
            self.statuses.schedule()
            return connection, None
        finally:
            record.lifting = None

    def _connection(self, config):
        """Соединение с обработчиками обратной связи: прогресс — всегда; запросы к модели — если в системе есть
        инференс (тогда же возможность `sampling` объявляется серверу). `config` — запись с подставленными
        переменными (`configs.variables`)."""
        from modules.mcp_tools.feedback import progress, roots, sampling
        from modules.mcp_tools.lib.mcpwire import session as wire_session, tools as wire_tools
        can_sample = sampling.inference_available(self.ctx)
        # TODO(М7, элицитация): возможность `elicitation` не объявляется — механика «задать вопрос» в системе ещё не
        # решена архитектором (дизайн-записка `design_mcp_tools_concept_mapping.md` §9); `elicitation/create` получает
        # «метод не поддерживается».
        connection = ServerConnection(self.ctx, config, self.settings, wire_session.client_capabilities(
            roots=True, roots_list_changed=True, sampling=can_sample))
        connection.notifications.register(wire_tools.PROGRESS, progress.on_progress)
        connection.notifications.register(wire_tools.LOG_MESSAGE, logs.on_log)
        for method in (wire_tools.TOOLS_LIST_CHANGED, wire_tools.RESOURCES_LIST_CHANGED,
                       wire_tools.PROMPTS_LIST_CHANGED):
            connection.notifications.register(method, self._on_list_changed)
        connection.requests.register(wire_tools.ROOTS_LIST, roots.on_list_roots)
        if can_sample:
            connection.requests.register(wire_tools.SAMPLING_CREATE, sampling.on_create_message)
        return connection

    def resync(self, record):
        """Пересинхронизация аватаров живого сервера задачей модуля (правка настроек, «список изменился»)."""
        if record.resyncs.request():
            self.ctx.kernel_spawn_task_non_atomic(self._resync_async, record,
                                                  name=f'mcp: пересинхронизация {record.config.name}')
        return None

    def _on_list_changed(self, connection, notification):
        """Сервер сказал, что его тулы (ресурсы, промпты) изменились: пересинхронизация аватаров задачей модуля;
        уведомления, пришедшие во время пересинхронизации, сливаются в одну следующую."""
        record = self.record(connection.server.name)
        if record is None or record.connection is not connection:
            return None
        connection.stale = True
        return self.resync(record)

    async def _resync_async(self, record):
        # Соединение — текущее на каждом проходе: сервер могли переподнять между запросом и проходом.
        finished = False
        try:
            while True:
                mark = record.resyncs.begin()
                await self.ctx.kernel_wait_world_resumed_async()
                connection = record.connection
                if connection is None or not connection.alive():
                    return None
                try:
                    if connection.stale:
                        connection.stale = False
                        await connection.refresh_async()
                except (OSError, mcpwire.McpWireError, mcpwire.RemoteError) as error:
                    self.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.list_failed',
                                                  f'сервер MCP {record.config.name!r}: пересинхронизация не удалась '
                                                  f'({type(error).__name__})')
                    record.skill_tools = None
                    catalog_changed(self.ctx)
                    return None
                self._sync(record, connection)
                if record.resyncs.finish(mark):
                    finished = True
                    return None
        finally:
            if not finished:
                record.resyncs.abandon()

    async def ensure_ready_async(self, record):
        """Живое соединение сервера. Мёртвый и поднимаемый — подъём (общий для одновременных вызовов) и
        синхронизация аватаров; не поднимаемый или не поднялся — `ServerUnavailableError` с текстом для агента."""
        connection = record.connection
        if connection is not None and connection.alive():
            return connection
        if (connection is not None or record.state == FAILED) and not record.liftable(self.settings):
            reason = connection.failure if connection is not None else record.failure
            raise ServerUnavailableError(self._text('server_not_liftable', server=record.config.name,
                                                    reason=reason or ''))
        connection, failure = await self._begin_lift(record, sync=True).result_async(self._sane)
        if connection is None:
            raise ServerUnavailableError(failure)
        return connection

    # --- аватары ---

    def _sync(self, record, connection):
        """Аватары сервера ← сведения последнего опроса: новые — регистрация (шаг `main.py`), изменённые —
        `kernel_update_tool_atomic` (работающие вызовы доживают со старой регистрацией), пропавшие — асинхронное
        удаление (ждёт живые вызовы)."""
        settings = self.settings
        plans, refused = building.plans(self.ctx, record, connection, settings)
        for mcp_name, reason in refused:
            self.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.tool_skipped',
                                          f'сервер MCP {record.config.name!r}, тул {mcp_name!r}: {reason}')
        current = {avatar.plan.mcp_name: avatar for avatar in self.avatars.values_snapshot()
                   if avatar.plan.server == record.config.name}
        for plan in plans:
            timeout, _output = tool_limits(settings, plan.server, plan.mcp_name)
            existing = current.pop(plan.mcp_name, None)
            if existing is not None:
                if plan != existing.plan or timeout != existing.info.default_timeout:
                    prepared = self.ctx.kernel_prepare_tool_description_non_atomic(
                        existing.name, plan.description, plan.arguments, literal=True)
                    with self.registering_avatar(existing.name, plan):
                        self.ctx.kernel_update_tool_atomic(existing.name, ToolChanges(
                            description=prepared, arguments=prepared.arguments, meta=plan.meta(existing.name),
                            group=plan.group, required=plan.required, default_timeout=timeout))
                continue
            self._register(plan, timeout)
        for gone in current.values():
            self.avatars.try_remove(gone.name)
            self.ctx.kernel_spawn_task_non_atomic(self._delete_async, gone.name,
                                                  name=f'mcp: снятие аватара {gone.name}')
        installed = {avatar.plan.mcp_name: avatar for avatar in self.avatars.values_snapshot()
                     if avatar.plan.server == record.config.name}
        rejected = {name for name, _reason in refused}
        rows = tuple((descriptor, installed.get(descriptor.name), descriptor.name in rejected)
                     for descriptor in connection.tools)
        if rows != record.skill_tools:
            record.skill_tools = rows
            catalog_changed(self.ctx)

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

    # --- пересборка набора серверов (импорт на ходу, слежение за файлами) ---

    def schedule_reload(self):
        """Перечитать конфиги и пересобрать набор серверов задачей модуля; запросы во время пересборки сливаются в
        одну следующую."""
        if self._reloads.request():
            self.ctx.kernel_spawn_task_non_atomic(self._reload_async, name='mcp: пересборка серверов')
        return None

    async def _reload_async(self):
        from modules.mcp_tools import state
        from modules.mcp_tools.configs import loading
        finished = False
        try:
            while True:
                mark = self._reloads.begin()
                await self.ctx.kernel_wait_world_resumed_async()     # инициатива: на паузе копится, не исполняется
                errors = {}
                entries = loading.read_configs(self.ctx, state.ADAPTERS, loading.config_files(self.settings), errors)
                await self.reconfigure_async(entries)
                self.import_errors = errors
                self.import_servers = self._peek_disabled_imports()
                self.statuses.schedule()
                if self._reloads.finish(mark):
                    finished = True
                    return None
        except ClockWaitAbandonedError:
            return None
        finally:
            if not finished:
                self._reloads.abandon()

    async def reconfigure_async(self, entries):
        """Набор серверов ← записи конфигов. Пропавший — остановка и снятие аватаров; новый — подъём и регистрация в
        порядке конфигов; сменивший способ подключения или включённость — переподъём; сменивший только пометки —
        пересинхронизация аватаров."""
        wanted, order = {}, []
        for file, config in entries:
            if config.name in wanted:
                self.ctx.kernel_notify_atomic(SEVERITY_ERROR, 'mcp_tools.config_error',
                                              f'{file}: сервер {config.name!r} уже описан в файле '
                                              f'{wanted[config.name][0]} — запись пропущена')
                continue
            wanted[config.name] = (file, config)
            order.append(config.name)
        for name in self.order:
            if name not in wanted:
                record = self.record(name)
                self.records.try_remove(name)
                if record is not None:
                    await self._retire_async(record, drop_avatars=True)
        lifts = []
        for name in order:
            file, source = wanted[name]
            config = self.effective(source)
            record = self.record(name)
            if record is None:
                record = ServerRecord(config, file, source.disabled)
                self.records.set(name, record)
                if not config.disabled:
                    lifts.append(record)
                continue
            relaunch = not record.config.same_launch(config) or record.config.disabled != config.disabled
            record.config, record.file = config, file
            record.config_disabled = source.disabled
            if relaunch:
                await self._retire_async(record, drop_avatars=config.disabled)
                if not config.disabled:
                    lifts.append(record)
            elif record.connection is not None and record.connection.alive():
                self.resync(record)
        self.order = tuple(order)
        catalog_changed(self.ctx)
        handles = [(record, self._begin_lift(record, sync=False)) for record in lifts]
        for record, handle in handles:
            connection, _ = await handle.result_async(self._sane)
            if connection is not None:
                self._sync(record, connection)
        self.statuses.schedule()
        return None

    async def _retire_async(self, record, *, drop_avatars):
        connection, record.connection, record.state = record.connection, None, DOWN
        record.skill_tools = None
        if connection is not None:
            await connection.close_async()
        if drop_avatars:
            for avatar in self.avatars.values_snapshot():
                if avatar.plan.server == record.config.name:
                    self.avatars.try_remove(avatar.name)
                    self.ctx.kernel_spawn_task_non_atomic(self._delete_async, avatar.name,
                                                          name=f'mcp: снятие аватара {avatar.name}')

    def _peek_disabled_imports(self):
        """Имена серверов в файлах выключенных импортов — только для строки состояния (решение владельца 30.10: человек
        видит, что в файле, прежде чем включить; подключения нет). Файл не прочитан или не узнан — имён нет, без
        оповещений: ошибкой это станет, только когда импорт включат."""
        from modules.mcp_tools import state
        from modules.mcp_tools.configs import loading
        from modules.mcp_tools.configs.adapters import parse_config
        from modules.mcp_tools.configs.model import ConfigError
        from modules.mcp_tools.transports.base import HINTS
        reader = self.ctx.kernel_get_act_atomic(act_names.FS_FILE_READ_ACT_NAME)
        found = {}
        for entry in self.settings.imports.values():
            if entry.enabled or not entry.path or entry.path in found:
                continue
            full = loading.resolve(entry.path)
            try:
                text = reader.run(full, hints=HINTS).value.decode('utf-8-sig')
                _, servers = parse_config(state.ADAPTERS, text, os.path.basename(full), entry.path)
            except (OSError, UnicodeDecodeError, ConfigError):
                continue
            found[entry.path] = tuple(server.name for server in servers)
        return found

    async def discover_async(self):
        """Поиск клиентов MCP на машине (Р4): новый найденный — выключенная сущность `[imports.<клиент>]` с путём.
        Чужие файлы при этом не читаются."""
        from modules.mcp_tools import sources
        create = {}
        for source, path in sources.discover(self.ctx, sources.places(self.ctx)):
            if source.name not in self.settings.imports:
                create[(IMPORTS, source.name)] = {'title': source.title, 'enabled': False, 'path': path,
                                                  'status': self._text('import_found')}
        if create:
            await own_settings.write_async(self.ctx, create=create)
            self.schedule_reload()          # имена серверов в найденных файлах — в строку состояния
        return None

    def retry_inputs(self):
        """Настройки изменились: серверы, не поднявшиеся без значений входов `${input:…}`, пробуют снова (значение
        могли вписать; секрет в копии настроек не виден, поэтому пробуют все такие)."""
        for record in self.enabled():
            if record.state == FAILED and record.lifting is None and \
                    any(kind == 'input' for kind, _name in variables.references(record.config)):
                self._begin_lift(record, sync=True)
        return None

    def lift_after_login(self, name):
        """Вход OAuth выполнен: сервер, который не поднялся из-за `401`, поднимается заново и синхронизирует аватары
        (живое соединение уже предъявляет новый токен — его не трогаем)."""
        record = self.record(name)
        if record is None or record.config.disabled:
            return None
        if record.connection is None or not record.connection.alive():
            self._begin_lift(record, sync=True)
        return None

    # --- остановка ---

    async def shutdown_async(self):
        await self.statuses.stop_async()
        for name in reversed(self.order):
            record = self.record(name)
            connection = record.connection if record is not None else None
            if connection is not None:
                record.connection, record.state = None, DOWN
                await connection.close_async()
        return None
