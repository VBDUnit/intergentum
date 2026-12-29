# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelToolManager` — реестр тулов и обвязка исполнения инструментальных активностей (концепт 044; арх 044;
арх 020 §2–§4; арх 030 §1; приложение к ТЗ 1.10; записка `design_tools_manager.md`).

Шасси (навык `kernel` §9): реестры имён и алиасов (`EntityRegistry` ядра, одно casefold-пространство), состояние тула
(`enabled`, `deleting`), реестр исполнений (`ConcurrentDict` id активности → запись), гейты регистрации, тикер
таймаутов (1 Гц, на паузе стоит), упрощённая регистрация «тул [+ приватный акт]», комнатные регистрации
(приложение §4а, третий круг: корень-тул из нагрузки следующего вызова, корень-агент через синхронную функцию
настройки под замком; без тела, без флага внешнего взаимодействия). Ни одного тула менеджер не знает по имени;
единственное тело, принадлежащее ядру, — ждун комнаты: он исполняется под именем и владельцем породившего
комнатного тула, а у комнаты от функции ядра создания комнат имени тула нет (её породил не тул).

Стык с менеджером активностей — швы, которые тот зовёт из своих атомарных операций (под `KernelLock`):
`resolve_for_launch` / `resolve_root_tool` / `check_call_arguments` / `room_call_parameters` / `masked_arguments`
при создании, `on_tool_activity_created` и `on_room_created` (регистрация исполнения, задача-обвязка),
`configure_room_root` (функция настройки корневой под замком от имени модуля) и `finish_stillborn_room` (комната,
не пережившая настройку), `on_activity_deleted` (отмена обвязки, побудка).
Обвязка — задача цикла вне замка: кадр «тело тула» и скоуп разрешённых актов по флагу тула → функция-проверка
вызывающего → тело → одна атомарная операция финала (финальное сообщение, событие «завершила исполнение»,
удаление внутренней дверью). Ограничение актов — механика менеджера актов; здесь только открывается скоуп.

Перебор состояний — записка §11: мутации реестров и состояния — под замком ядра; число живых активностей тула не
хранится, а считается по реестру активностей; отмена задачи всегда уходит в поток цикла; финал атомарен, повторная
отмена завершившейся задачи — пустая.
"""
import asyncio
import dataclasses
import contextvars
import functools
import inspect

from kernel import system_acts
from kernel.action_context import (ActionFrame, FRAME_MODULE_FUNCTION, FRAME_TOOL_BODY, acting_as_kernel_scope,
                                   action_context_snapshot, current_identity, frame_scope, identity_of)
from kernel.acts.errors import ActRegistrationError
from kernel.errors.boundary import report_boundary
from kernel.errors.kinds import ErrorKind
from kernel.acts.model import ASYNC, PRIVATE, ActArgument
from kernel.acts.scope import allowed_acts_scope, unrestricted_acts_scope
from kernel.atomic import atomic_operation
from kernel.entities.activity import ISOLATIONS, PAYLOAD_ARGUMENT, RoomActivity, ToolActivity, ToolLaunchParams
from kernel.entities.chunks import Chunk, TextChunk
from kernel.entities.message import Message
from kernel.entities.random import process_random_bytes
from kernel.events import EventPayload, declare_operation_events
from kernel.lib import wildcards
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.subsystem import KernelSubsystem
from kernel.tasks import schedule_or_defer_detached_kernel_task, spawn_detached_kernel_task, stop_kernel_timer_async
from kernel.tools import gates, help as tool_help, texts
from kernel.tools.model import ExecutionEndedPayload, ExecutionLifetime, TOOL_EXECUTION_ENDED
from kernel.tools.errors import (ExecutionAliveError, NotInToolBodyError, RestoredBodyError, ToolArgumentsError,
                                 ToolDeletingError, ToolDisabledError, ToolFailedError, ToolInUseError,
                                 ToolNotFoundError, ToolRegistrationError)
from kernel.tools.model import (ABSENT, ADDITIONAL_TOOLS_DESCRIPTION, ADDITIONAL_TOOLS_GROUP, CHUNKS, OUTCOME_ERROR,
                                OUTCOME_RESULT, OUTCOME_STOPPED, OUTCOME_VOID, STAGE_CHECKING, STAGE_FINISHING,
                                STAGE_RUNNING, STAGE_WAITING_LOOP, STAGE_WAITING_RESUME, STOP_CANCELLED, STOP_DELETED, STOP_SHUTDOWN,
                                STOP_TIMEOUT, STOP_UNLOADED, TEXT, TOOL_BODY_FINISHED_AFTER_DELETE, TOOL_FINISHED,
                                GroupInfo, RoomAgentRootCreateParameters, RoomToolChanges, RoomToolInfo,
                                RoomToolRootCreateParameters, RunningTool, SimpleToolRegistration, Tool, ToolChanges,
                                ToolFinishedPayload, ToolInfo, allowed_isolations)
from sync import settings as sync_settings
from sync.async_floor import AsyncAutoResetEvent
from sync.tasks import TaskHandle
from sync.busy_cell import BusyCell
from sync.collections_concurrent import ConcurrentDict
from sync.collections_rw import ReadWriteDict
from kernel.registry import EntityRegistry, emit_registry_after, emit_registry_before, wait_idle_async
from sync.timers import AsyncPeriodicTimer

#: Производные события операций реестра (050 §2).
REGISTER = declare_operation_events('kernel_register_tool_atomic')
REGISTER_SIMPLE = declare_operation_events('kernel_register_simple_tool_atomic')
REGISTER_TOOL_ROOM = declare_operation_events('kernel_register_tool_room_tool_atomic')
REGISTER_AGENT_ROOM = declare_operation_events('kernel_register_agent_room_tool_atomic')
UPDATE = declare_operation_events('kernel_update_tool_atomic')
DELETE = declare_operation_events('kernel_delete_tool_atomic')
DELETE_ASYNC = declare_operation_events('kernel_delete_tool_async')
SET_ENABLED = declare_operation_events('kernel_set_tool_enabled_atomic')

#: Алфавит суффикса имени авто-акта упрощённой регистрации: base32 без гласных (арх 044 §5, техника «мяса» 005).
_SUFFIX_ALPHABET = 'bcdfghjklmnpqrstvwxz23456789'
_SUFFIX_LENGTH = 6
#: Имя авто-акта — по канону имён актов 041 §9 (сегменты через точку): `act_for_tool.<тул>.<суффикс>`.
SIMPLE_ACT_PREFIX = 'act_for_tool'


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class ToolRegistryPayload(EventPayload):
    """Нагрузка производных событий реестра тулов."""

    tool: str = ''
    owner: str = ''
    operation: str = ''


class _ToolState:
    """Изменяемое состояние тула (отдельно от frozen-регистрации); меняется только под `KernelLock`."""

    __slots__ = ('enabled', 'gate')

    def __init__(self):
        self.enabled = True
        #: Ячейка занятости (`sync/busy_cell.py`; ТЗ 1.15ж, пакет 2.1): у тула — только биты закрытия (удаление с
        #: ожиданием, выгрузка владельца); занятость считается по живым активностям и исполнениям, не по входам.
        self.gate = BusyCell()

    @property
    def deleting(self):
        return self.gate.closed


class _HeldToolClosed(Exception):
    """Тул удаляют с ожиданием (или снимают выгрузкой владельца), пока его тело удержано до снятия паузы: тело не
    начиналось — ждать его нечего, обвязка кончает его финалом «остановлен» (вердикт к разбору дедлоков паузы, п.2)."""


_current_lifetime = contextvars.ContextVar('tool_execution_lifetime', default=None)


class Execution:
    """Запись реестра исполнений (арх 020 §3): что исполняется, кем, с каким таймаутом и причиной остановки."""

    __slots__ = ('activity_id', 'tool', 'tool_name', 'owner', 'room_id', 'caller', 'launch_check', 'body',
                 'real_arguments', 'external', 'timeout', 'elapsed_ticks', 'handle', 'stage', 'stop_reason', 'started',
                 'lifetime', 'is_waiter', 'kernel_body', 'pause_aware', 'deferred_configure', 'error_code')

    def __init__(self, activity_id, tool, tool_name, owner, room_id, caller, launch_check, body, real_arguments,
                 external, timeout, is_waiter=False, kernel_body=False):
        self.activity_id = activity_id
        self.lifetime = ExecutionLifetime(activity_id)
        self.tool = tool
        self.tool_name = tool_name
        self.owner = owner
        self.room_id = room_id
        self.caller = caller
        self.launch_check = launch_check
        self.body = body
        self.real_arguments = real_arguments
        self.external = external
        self.timeout = timeout
        self.elapsed_ticks = 0
        self.handle = None
        self.stage = STAGE_WAITING_LOOP
        self.stop_reason = None
        self.started = None
        self.is_waiter = is_waiter
        #: Тело ставит ядро (ждун и тело удалённой комнаты, обрыв воскрешения): на паузе его запуск не держится —
        #: это движок, не работа агентов (вердикт 8 ТЗ 1.15з); функция-проверка модуля держится всегда.
        self.kernel_body = kernel_body or is_waiter
        #: Тул сам соблюдает паузу (арх 044 §7г): флаг — из регистрации на момент создания записи (у воскрешённого — из
        #: текущей регистрации по имени), не у тела: подменённое подписчиком тело стартует так же.
        self.pause_aware = tool is not None and tool.pause_aware
        #: У ждуна комнаты с корнем-агентом и функцией-проверкой: `(комнатный тул, аргументы вызова)` — настройка
        #: корневой отложена до успеха проверки (приложение §4а); иначе `None`.
        self.deferred_configure = None
        self.error_code = None

    @property
    def holds_on_pause(self):
        """Запуск ждёт снятия паузы: тело модуля без флага `pause_aware` (ТЗ 1.15з §2.4; арх 044 §7г) или функция-проверка
        — она код вызывающего и держится всегда."""
        return (not self.kernel_body and not self.pause_aware) or self.launch_check is not None

    def snapshot(self):
        return RunningTool(self.activity_id, self.tool_name, self.owner, self.room_id, self.started, self.stage,
                           self.stop_reason, self.timeout, self.elapsed_ticks)


class KernelToolManager(KernelSubsystem):
    """Подсистема тулов: реестр с гейтами, чтения, изменение и удаление, обвязка исполнения, таймауты."""

    STOP_CANCELLED = STOP_CANCELLED
    STOP_UNLOADED = STOP_UNLOADED

    def __init__(self, kernel):
        super().__init__(kernel, 'tools')
        settings = kernel.settings
        self._registry = EntityRegistry('tools.registry')         # имя → `Tool`; снимок для чтений публикует реестр
        self._aliases = EntityRegistry('tools.aliases')           # алиас → имя тула
        #: Опубликованные снимки реестров (casefold → …): подменяются целиком под `KernelLock`, читаются безлоково.
        self._state = ConcurrentDict('tools.state')
        self._executions = ConcurrentDict('tools.executions')
        #: Модуль → {имя тула → секунды} (оператор, `[tool_timeouts]`; шов 1.13); меняется и на ходу (наблюдатель
        #: настроек менеджера модулей, ТЗ `TZ_kernel_settings_live` К3) — RW-словарь слоя.
        self._overrides = ReadWriteDict('tools.timeout_overrides')
        self._tick = settings.tools_timeout_tick
        self._quantum = settings.tools_wait_quantum
        self._changes = AsyncAutoResetEvent(name='tools.changes')
        self._timer = None
        self._events = None
        self._activities = None
        self._variant = 0

    # --- сборка ---

    def _start(self):
        self._events = self._kernel.events
        self._activities = self._kernel.activities
        self._timer = AsyncPeriodicTimer(self._tick, self._tick_async, name='tools.timeouts',
                                         sanity=self._kernel.is_alive, on_error=self._tick_failed)

    async def _shutdown_async(self):
        await stop_kernel_timer_async(self._kernel, self._timer)

    def _shutdown(self):
        timer = self._timer
        if timer is not None and timer.is_running():
            timer.stop()
        for execution in self._executions.values_snapshot():
            if execution.stop_reason is None:
                execution.stop_reason = STOP_SHUTDOWN
                self._cancel_task(execution)

    def _on_event_loop_attached(self, loop):
        self._timer.start(loop, spawn=spawn_detached_kernel_task)
        return 0

    # --- служебное ---

    def _language(self):
        return self._kernel.language

    def _quantum_value(self):
        return self._quantum if self._quantum is not None else sync_settings.current().quantum

    def _registry_event(self, pair, index, tool, owner, operation):
        """Пара событий реестра: `index` 0 — «перед» (вето есть отказ), 1 — «после» (вето даёт предупреждение)."""
        def payload():
            return ToolRegistryPayload(tool=tool, owner=owner, operation=operation)
        if index:
            return emit_registry_after(self._events, pair[1], payload, self._notify, 'tools.veto_ignored')
        return emit_registry_before(self._events, pair[0], payload, ToolRegistrationError, f'{operation} тула «{tool}»')

    def _visible(self, tool, identity):
        return tool.visible or tool.owner == identity

    def _lookup(self, text, include_aliases=False):
        """Резолв строки в тул двумя эшелонами (арх 044 §1): имена, затем алиасы; `(tool, by_alias)` либо `None`."""
        key = text.casefold() if isinstance(text, str) else None
        if key is None:
            return None
        tool = self._registry.get(key)
        if tool is not None:
            return tool, False
        if include_aliases:
            name = self._aliases.get(key)
            if name is not None:
                return self._registry.get(name), True
        return None

    def _state_of(self, name):
        found, state = self._state.try_get(name)
        return state if found else None

    def _effective_timeout(self, tool):
        found, overrides = self._overrides.try_get(tool.owner)
        if found and tool.name in overrides:
            return overrides[tool.name]
        return tool.default_timeout

    def _info(self, tool):
        fields = (tool.name, tool.aliases, dict(tool.description), tool.group, tool.visible, tool.required,
                  tool.external, tool.meta, tool.arguments, tool.wraps_next_call, tool.default_timeout,
                  self._effective_timeout(tool), dict(tool.timeout_text) if tool.timeout_text else None,
                  tool.owner, tool.pause_aware, self._language)
        state = self._state_of(tool.name)
        enabled = state is not None and state.enabled
        if tool.is_room_tool:
            return RoomToolInfo(*fields, tool.room_root, help=tool.help, enabled=enabled)
        return ToolInfo(*fields, help=tool.help, enabled=enabled)

    def _require(self, name, identity, *, for_owner=False):
        found = self._lookup(name)
        if found is None or not self._visible(found[0], identity):
            raise ToolNotFoundError(f'тул «{name}» не зарегистрирован')
        tool = found[0]
        if for_owner and tool.owner != identity:
            raise ToolRegistrationError(f'тул «{tool.name}» принадлежит модулю «{tool.owner}»: менять и удалять '
                                        f'может только владелец')
        return tool

    def _check_collisions(self, name, aliases, *, except_tool=None):
        for key in (name,) + aliases:
            owner = self._registry.get(key)
            if owner is None:
                alias_of = self._aliases.get(key)
                owner = self._registry.get(alias_of) if alias_of is not None else None
            if owner is None or owner is except_tool:
                continue
            state = self._state_of(owner.name)
            if state is not None and state.deleting:
                raise ToolRegistrationError(f'строка «{key}» занята тулом «{owner.name}», который ещё удаляется — '
                                            f'подожди завершения удаления')
            raise ToolRegistrationError(f'строка «{key}» занята: имя или алиас тула «{owner.name}» '
                                        f'(одно пространство имён и алиасов, без учёта регистра)')

    def _live_activity_ids(self, name):
        """Живые инструментальные активности тула (у комнатного тула — порождённые им комнаты: у них его имя)."""
        return self._activities.kernel_get_activities_of_tool_atomic(name)

    def _tool_busy(self, name):
        return bool(self._live_activity_ids(name)) or any(
            execution.tool_name == name and not execution.is_waiter for execution in self._executions.values_snapshot())

    def _build(self, name, body, description, arguments, *, aliases, group, external, meta, visible, required,
               wraps_next_call, default_timeout, timeout_text, owner, room_root=None, pause_aware=False, previous=None):
        key = gates.check_tool_name(name)
        pause_aware = gates.check_pause_aware(key, pause_aware)
        aliases = gates.check_aliases(key, aliases)
        if room_root is None:
            gates.check_body(key, body)
        prepared = tool_help.checked(key, description, arguments, previous)
        description, arguments = prepared.source, prepared.arguments
        if room_root is not None:
            # Комнатный тул (§4а): вид корня задан регистрацией и не меняется; корень-тул — только тул высшего
            # порядка (нагрузка следующего вызова), корень-агент — никогда.
            expected = RoomToolRootCreateParameters if wraps_next_call else RoomAgentRootCreateParameters
            room_root = gates.check_room_root(key, room_root, arguments, expected)
            external = False
        group = gates.check_group(key, group)
        if group is None and not required:
            group = ADDITIONAL_TOOLS_GROUP
        return Tool(key, aliases, description, group, bool(visible), bool(required), bool(external),
                    gates.check_meta(key, meta), arguments, body, bool(wraps_next_call),
                    gates.check_timeout(key, default_timeout), gates.check_timeout_text(key, timeout_text), owner,
                    room_root, pause_aware, prepared)

    def _add(self, tool):
        self._check_collisions(tool.name, tool.aliases)
        self._registry.set(tool.name, tool)
        for alias in tool.aliases:
            self._aliases.set(alias, tool.name)
        self._state.set(tool.name, _ToolState())

    def _remove(self, tool):
        self._registry.try_remove(tool.name)
        for alias in tool.aliases:
            self._aliases.try_remove(alias)
        self._state.try_remove(tool.name)

    # --- регистрация, изменение, удаление ---

    def kernel_prepare_tool_description_non_atomic(self, name, description, arguments=(), *, literal=False):
        from kernel.atomic import GATE_RENDER, assert_allowed_here
        assert_allowed_here(GATE_RENDER)
        return tool_help.prepare(self._kernel, name, description, arguments, literal=literal)

    def kernel_render_tool_description_non_atomic(self, info, language=None, **options):
        from kernel.tools.presentation import render
        return render(self._kernel, info, language, **options)

    def kernel_register_tool_non_atomic(self, name, body, description, arguments=(), **options):
        prepared = self.kernel_prepare_tool_description_non_atomic(name, description, arguments)
        return self.kernel_register_tool_atomic(name, body, prepared, prepared.arguments, **options)

    def kernel_register_agent_room_tool_non_atomic(self, name, description, arguments, root, **options):
        prepared = self.kernel_prepare_tool_description_non_atomic(name, description, arguments)
        return self.kernel_register_agent_room_tool_atomic(name, prepared, prepared.arguments, root, **options)

    @atomic_operation('tools.register')
    def kernel_register_tool_atomic(self, name, body, description, arguments=(), *, aliases=(), group=None,
                                    external=False, meta=(), visible=True, required=True, wraps_next_call=False,
                                    default_timeout, timeout_text=None, pause_aware=False):
        """Полная регистрация от имени вызывающего (идентичность из контекста); гейты — `kernel/tools/gates.py`.
        `pause_aware` — тул сам соблюдает паузу (арх 044 §7г): только по перечню архитектора, сверяет линтер."""
        owner = current_identity()
        tool = self._build(name, body, description, arguments, aliases=aliases, group=group, external=external,
                           meta=meta, visible=visible, required=required, wraps_next_call=wraps_next_call,
                           default_timeout=default_timeout, timeout_text=timeout_text, owner=owner,
                           pause_aware=pause_aware)
        self._check_collisions(tool.name, tool.aliases)
        self._registry_event(REGISTER, 0, tool.name, owner, 'регистрация')
        self._add(tool)
        self._registry_event(REGISTER, 1, tool.name, owner, 'регистрация')
        return self._info(tool)

    def _register_room_tool(self, events, name, description, arguments, root, wraps_next_call, aliases, group, meta,
                            visible, required, default_timeout, timeout_text, what):
        owner = current_identity()
        tool = self._build(name, None, description, arguments, aliases=aliases, group=group, external=False, meta=meta,
                           visible=visible, required=required, wraps_next_call=wraps_next_call,
                           default_timeout=default_timeout, timeout_text=timeout_text, owner=owner, room_root=root)
        self._check_collisions(tool.name, tool.aliases)
        self._registry_event(events, 0, tool.name, owner, what)
        self._add(tool)
        self._registry_event(events, 1, tool.name, owner, what)
        return self._info(tool)

    @atomic_operation('tools.register_tool_room')
    def kernel_register_tool_room_tool_atomic(self, name, description, arguments=(),
                                              root=RoomToolRootCreateParameters(), *, aliases=(), group=None, meta=(),
                                              visible=True, required=True, default_timeout, timeout_text=None):
        """Комнатный тул с корнем-тулом (приложение §4а): корневая — из нагрузки следующего вызова под `tool`;
        `wraps_next_call` ставит ядро; тела и флага внешнего взаимодействия нет. При вызове ядро одной атомарной
        операцией создаёт комнату с корневой и вешает ядерный ждун."""
        return self._register_room_tool(REGISTER_TOOL_ROOM, name, description, arguments, root, True, aliases, group,
                                        meta, visible, required, default_timeout, timeout_text,
                                        'регистрация комнатного тула с корнем-тулом')

    @atomic_operation('tools.register_agent_room')
    def kernel_register_agent_room_tool_atomic(self, name, description, arguments, root, *, aliases=(), group=None,
                                               meta=(), visible=True, required=True, default_timeout,
                                               timeout_text=None):
        """Комнатный тул с корнем-агентом (приложение §4а): `root.configure(agent, **аргументы_вызова) -> bool` —
        синхронная функция настройки корневой, которую ядро зовёт под замком сразу после создания пустой корневой,
        от имени модуля-регистратора; отказ, исключение или удаление корневой — комната завершается с ошибкой."""
        return self._register_room_tool(REGISTER_AGENT_ROOM, name, description, arguments, root, False, aliases, group,
                                        meta, visible, required, default_timeout, timeout_text,
                                        'регистрация комнатного тула с корнем-агентом')

    @atomic_operation('tools.register_simple')
    def kernel_register_simple_tool_atomic(self, name, body, description, arguments, categories, *, external,
                                           compress_prompt=None, meta=(), aliases=(), group=None, visible=True,
                                           required=True, wraps_next_call=False, default_timeout, timeout_text=None):
        """Упрощённая регистрация (арх 044 §5): внутренний — только тул; внешний — приватный акт модуля
        `act_for_tool.<имя>.<суффикс>` с телом автора и тул, чьё тело зовёт этот акт; ключи меты по канону."""
        owner = current_identity()
        key = gates.check_tool_name(name)
        categories = gates.check_categories(key, categories)
        meta = list(gates.check_meta(key, meta))
        if compress_prompt is not None:
            if not isinstance(compress_prompt, str) or not compress_prompt:
                raise ToolRegistrationError(f'тул «{key}»: compress_prompt — непустая строка-шаблон')
            meta.append(('compress.result_prompt', compress_prompt))
        description = tool_help.checked(key, description, arguments)
        arguments = description.arguments
        act_name = None
        tool_body = body
        if external:
            gates.check_body(key, body)
            arguments_checked = arguments
            act_name = f'{SIMPLE_ACT_PREFIX}.{key}.{self._suffix()}'
            act_arguments = tuple(ActArgument(argument.name, secret=argument.secret,
                                              kind='str' if argument.kind == TEXT else 'tuple')
                                  for argument in arguments_checked)
            try:
                act = self._kernel.acts.kernel_register_act_atomic(
                    act_name, body, categories, act_arguments, ASYNC,
                    description.root.body('en').text, visibility=PRIVATE)
            except ActRegistrationError as error:
                raise ToolRegistrationError(f'тул «{key}»: тело не годится в акт внешнего взаимодействия: {error}') from None
            names = tuple(argument.name for argument in arguments_checked)

            async def call_act(**kwargs):
                return (await act.run_async(*[kwargs.get(item) for item in names])).value

            tool_body = call_act
            meta.extend((('simple_category', categories), ('auto_export_mark', categories),
                         ('auto_import_mark', categories)))
        try:
            tool = self._build(key, tool_body, description, arguments, aliases=aliases, group=group, external=external,
                               meta=tuple(meta), visible=visible, required=required, wraps_next_call=wraps_next_call,
                               default_timeout=default_timeout, timeout_text=timeout_text, owner=owner)
            self._check_collisions(tool.name, tool.aliases)
            self._registry_event(REGISTER_SIMPLE, 0, tool.name, owner, 'упрощённая регистрация')
            self._add(tool)
        except BaseException:
            if act_name is not None:
                self._kernel.acts.kernel_delete_act_atomic(act_name)
            raise
        self._registry_event(REGISTER_SIMPLE, 1, tool.name, owner, 'упрощённая регистрация')
        return SimpleToolRegistration(self._info(tool), act_name)

    @staticmethod
    def _suffix():
        """6 знаков: первый — буква (сегмент имени акта не начинается с цифры, 041 §9), далее — base32 без гласных."""
        data = process_random_bytes(_SUFFIX_LENGTH)
        letters = _SUFFIX_ALPHABET.rstrip('23456789')
        return letters[data[0] % len(letters)] + ''.join(_SUFFIX_ALPHABET[byte % len(_SUFFIX_ALPHABET)]
                                                          for byte in data[1:])

    @atomic_operation('tools.update')
    def kernel_update_tool_atomic(self, name, changes):
        """Изменение тула — подмена регистрации (приложение к ТЗ 1.10 §2): видна новым вызовам, работающее тело
        доживает со старой; имя, алиасы и флаг внешнего взаимодействия изменению не подлежат."""
        if not isinstance(changes, ToolChanges):
            raise ToolRegistrationError(f'изменения тула — ToolChanges, получено {type(changes).__name__}')
        owner = current_identity()
        tool = self._require(name, owner, for_owner=True)
        if tool.is_room_tool != isinstance(changes, RoomToolChanges):
            raise ToolRegistrationError(f'тул «{tool.name}»: {"комнатному тулу — RoomToolChanges" if tool.is_room_tool else "обычному тулу — ToolChanges, не RoomToolChanges"}')
        for field in ('name', 'aliases', 'external'):
            if getattr(changes, field) is not ABSENT:
                raise ToolRegistrationError(f'тул «{tool.name}»: поле «{field}» изменению не подлежит — '
                                            f'удали тул и зарегистрируй заново')
        values = {
            'description': tool.description if changes.description is ABSENT else changes.description,
            'arguments': tool.arguments if changes.arguments is ABSENT else changes.arguments,
            'meta': tool.meta if changes.meta is ABSENT else changes.meta,
            'group': tool.group if changes.group is ABSENT else changes.group,
            'visible': tool.visible if changes.visible is ABSENT else changes.visible,
            'required': tool.required if changes.required is ABSENT else changes.required,
            'wraps_next_call': tool.wraps_next_call if changes.wraps_next_call is ABSENT else changes.wraps_next_call,
            'default_timeout': tool.default_timeout if changes.default_timeout is ABSENT else changes.default_timeout,
            'timeout_text': tool.timeout_text if changes.timeout_text is ABSENT else changes.timeout_text,
        }
        if values['description'] is tool.description:
            values['description'] = dict(tool.description)
        if values['timeout_text'] is tool.timeout_text and tool.timeout_text is not None:
            values['timeout_text'] = dict(tool.timeout_text)
        replaced = self._build(tool.name, tool.body, values['description'], values['arguments'], aliases=tool.aliases,
                               group=values['group'], external=tool.external, meta=values['meta'],
                               visible=values['visible'], required=values['required'],
                               wraps_next_call=values['wraps_next_call'], default_timeout=values['default_timeout'],
                               timeout_text=values['timeout_text'], owner=owner,
                               room_root=(tool.room_root if changes.root is ABSENT else changes.root)
                               if tool.is_room_tool else None, pause_aware=tool.pause_aware, previous=tool.help)
        self._registry_event(UPDATE, 0, tool.name, owner, 'изменение')
        self._registry.set(tool.name, replaced)
        self._registry_event(UPDATE, 1, tool.name, owner, 'изменение')
        return self._info(replaced)

    @atomic_operation('tools.delete')
    def kernel_delete_tool_atomic(self, name):
        """Удалить сейчас — только владелец; живые инструментальные активности → ошибка со списком их id."""
        owner = current_identity()
        tool = self._require(name, owner, for_owner=True)
        live = self._live_activity_ids(tool.name)
        if live:
            raise ToolInUseError(tool.name, live)
        self._registry_event(DELETE, 0, tool.name, owner, 'удаление')
        self._remove(tool)
        self._registry_event(DELETE, 1, tool.name, owner, 'удаление')

    @atomic_operation('tools.mark_deleting')
    def _mark_deleting_atomic(self, name, deleting):
        owner = current_identity()
        tool = self._require(name, owner, for_owner=True) if deleting else self._registry.get(name)
        if tool is None:
            return None
        state = self._state_of(tool.name)
        if deleting:
            if not state.gate.close():
                raise ToolDeletingError(f'тул «{tool.name}» уже удаляется (асинхронное удаление идёт)')
        else:
            state.gate.reopen()                 # закрытый выгрузкой владельца остаётся закрытым
        return tool

    @atomic_operation('tools.finish_delete')
    def _finish_delete_atomic(self, tool):
        """Снять тул после нуля живых — перепроверка под замком (между проверкой и снятием могла родиться активность)."""
        if self._tool_busy(tool.name):
            return False
        self._remove(tool)
        return True

    async def kernel_delete_tool_async(self, name):
        """С момента вызова тул невидим и невызываем (арх 044 §6); ожидание нуля живых по Правилу 3; отмена
        ожидания возвращает тул в строй."""
        tool = self._mark_deleting_atomic(name, True)
        owner = tool.owner
        before = self._events.kernel_emit_non_atomic(DELETE_ASYNC[0], ToolRegistryPayload(
            tool=tool.name, owner=owner, operation='асинхронное удаление'))
        if before.vetoed:                       # вето «перед» отменяет удаление (ТЗ 1.15ж, пакет 2.3: аналог MM-06)
            self._mark_deleting_atomic(tool.name, False)
            before.raise_if_vetoed(ToolRegistrationError, f'асинхронное удаление тула «{tool.name}»')
        try:
            if not await wait_idle_async(self._kernel, self._changes,
                                         lambda: self._tool_busy(tool.name) or not self._finish_delete_atomic(tool),
                                         quantum=self._quantum_value()):
                raise RuntimeError(f'ядро завершено во время удаления тула «{tool.name}»')
        except asyncio.CancelledError:
            self._mark_deleting_atomic(tool.name, False)
            raise
        self._events.kernel_emit_non_atomic(DELETE_ASYNC[1], ToolRegistryPayload(tool=tool.name, owner=owner,
                                                                                 operation='асинхронное удаление'))

    @atomic_operation('tools.set_enabled')
    def kernel_set_tool_enabled_atomic(self, name, enabled):
        owner = current_identity()
        tool = self._require(name, owner, for_owner=True)
        self._registry_event(SET_ENABLED, 0, tool.name, owner, 'включение' if enabled else 'выключение')
        self._state_of(tool.name).enabled = bool(enabled)
        self._registry_event(SET_ENABLED, 1, tool.name, owner, 'включение' if enabled else 'выключение')

    def set_module_timeout_overrides(self, module, overrides):
        """Служебный шов для менеджера модулей (приложение 1.10 §12): переопределения оператора из `[tool_timeouts]`
        модуля. Зовётся при загрузке модуля, до его `init`, и при изменении файла настроек на ходу (наблюдатель
        менеджера модулей; под замком ядра) — тогда срок пересчитывается и у уже работающих исполнений тулов модуля
        (решение архитектора 21.10: поднял таймаут — идущий вызов не падает по старому сроку): прошедшее время
        сохраняется, новый срок — от старта; новый меньше прошедшего — остановка таймаутом на ближайшем такте."""
        checked = {}
        for tool_name, seconds in dict(overrides).items():
            checked[gates.check_name(tool_name)] = gates.check_timeout(tool_name, seconds, 'переопределение таймаута')
        identity = identity_of(module)
        self._overrides.set(identity, checked)
        for execution in self._executions.values_snapshot():
            tool = execution.tool
            if tool is not None and tool.owner == identity and execution.stop_reason is None:
                execution.timeout = self._effective_timeout(tool)

    def _tools_of(self, identity):
        return tuple(tool for tool in self._registry.values() if tool.owner == identity)

    @atomic_operation('tools.stop_executions_of')
    def kernel_stop_tool_executions_of_atomic(self, module, reason):
        """Штатно остановить живые исполнения тулов модуля с причиной (выгрузка — `STOP_UNLOADED`); вернуть
        кортеж id активностей, которым отправлена отмена (зовёт менеджер модулей)."""
        identity = identity_of(module)
        stopped = []
        for execution in self._executions.values_snapshot():
            if execution.owner == identity and execution.stop_reason is None and not execution.is_waiter:
                execution.stop_reason = reason
                self._cancel_task(execution)
                stopped.append(execution.activity_id)
        return tuple(stopped)

    @atomic_operation('tools.retire_of')
    def _retire_tools_of_atomic(self, module, reason):
        """Закрыть двери тулов модуля (новые вызовы отклонены как у удаляемого), остановить исполнения; вернуть
        id комнат его комнатных тулов (сносятся вне замка: снос — долгая атомарная)."""
        identity = identity_of(module)
        rooms = []
        for tool in self._tools_of(identity):
            state = self._state_of(tool.name)
            if state is not None:
                state.gate.retire()
            if tool.is_room_tool:
                rooms.extend(self._live_activity_ids(tool.name))
        self.kernel_stop_tool_executions_of_atomic(module, reason)
        return tuple(rooms)

    def _owner_busy(self, identity):
        return any(self._tool_busy(tool.name) for tool in self._tools_of(identity))

    async def kernel_retire_tools_of_async(self, module, reason, deadline=None):
        """Выгрузка модуля (ТЗ 1.13 §1 п.9): двери его тулов закрыты, живые исполнения остановлены с причиной,
        комнаты его комнатных тулов снесены, ожидание нуля живых по Правилу 3 — до `deadline` (момент монотонных часов
        `sys.time.monotonic`; `None` — пока ядро живо). Вернуть, дождались ли нуля: дедлайн вышел или ядро умерло —
        `False`, тулы остаются закрытыми. Тулы остаются в реестре — их снимает `unload` модуля или менеджер модулей."""
        rooms = self._retire_tools_of_atomic(module, reason)
        for room_id in rooms:
            self._activities.kernel_delete_room_if_exists_long_atomic(room_id)   # снесена другим — не ошибка (X-22)
        identity = identity_of(module)
        return await wait_idle_async(self._kernel, self._changes, lambda: self._owner_busy(identity), deadline,
                                     self._quantum_value())

    @atomic_operation('tools.discard')
    def kernel_discard_tool_atomic(self, name):
        """Снять тул владельца несмотря на живые исполнения — только при завершении системы, когда ожидание вышло
        за дедлайн (ТЗ 1.13 §1 п.9); тела, которые ещё дорабатывают, финишируют «после удаления» штатно."""
        owner = current_identity()
        tool = self._require(name, owner, for_owner=True)
        self._registry_event(DELETE, 0, tool.name, owner, 'принудительное снятие')
        self._remove(tool)
        self._registry_event(DELETE, 1, tool.name, owner, 'принудительное снятие')

    @atomic_operation('tools.delete_all_of')
    def kernel_delete_all_tools_of_atomic(self, module):
        """Страховочная зачистка при выгрузке модуля (зовёт менеджер модулей): снять все тулы владельца, что
        остались мимо журнала контекста; вернуть кортеж имён."""
        identity = identity_of(module)
        removed = []
        for tool in self._tools_of(identity):
            self._remove(tool)
            removed.append(tool.name)
            self._notify(SEVERITY_WARNING, 'tools.tool_auto_removed',
                         f'тул «{tool.name}» модуля «{module}» снят при выгрузке: модуль не снял его сам')
        return tuple(removed)

    # --- чтения ---

    def _reads_visible(self, tool, identity):
        state = self._state_of(tool.name)
        return self._visible(tool, identity) and state is not None and not state.deleting

    @atomic_operation('tools.find')
    def kernel_find_tool_atomic(self, text, include_aliases=False):
        found = self._lookup(text, include_aliases)
        if found is None or not self._reads_visible(found[0], current_identity()):
            return None
        return self._info(found[0]), found[1]

    @atomic_operation('tools.exists')
    def kernel_tool_exists_atomic(self, name):
        found = self._lookup(name)
        return found is not None and self._reads_visible(found[0], current_identity())

    @atomic_operation('tools.get_all')
    def kernel_get_tools_atomic(self):
        identity = current_identity()
        return tuple(self._info(tool) for key, tool in self._registry.items()
                     if self._reads_visible(tool, identity))

    @atomic_operation('tools.get_in_group')
    def kernel_get_tools_in_group_atomic(self, group):
        identity = current_identity()
        return tuple(self._info(tool) for key, tool in self._registry.items()
                     if tool.group == group and self._reads_visible(tool, identity))

    @atomic_operation('tools.find_many')
    def kernel_find_tools_atomic(self, pattern, max_results=64):
        """Видимые тулы по подстановочному шаблону `*`/`?` (не регулярное выражение)."""
        if not isinstance(pattern, str) or not pattern:
            raise ValueError('шаблон поиска тулов — непустая строка')
        if not isinstance(max_results, int) or max_results < 1:
            raise ValueError('max_results — целое ≥ 1')
        identity = current_identity()
        pattern = pattern.casefold()
        out = []
        for key, tool in self._registry.items():
            if wildcards.matches(pattern, key) and self._reads_visible(tool, identity):
                out.append(self._info(tool))
                if len(out) >= max_results:
                    break
        return tuple(out)

    @atomic_operation('tools.validate_call')
    def kernel_validate_tool_call_atomic(self, params):
        """Проверить доступность регистрации и форму аргументов без создания активности."""
        if not isinstance(params, ToolLaunchParams):
            raise TypeError('ожидались параметры вызова ToolLaunchParams')
        tool = self.resolve_for_launch(params.tool_name)
        return tuple(self.check_call_arguments(tool, params.arguments).items())

    @atomic_operation('tools.get_info')
    def kernel_get_tool_info_atomic(self, name):
        found = self._lookup(name)
        if found is None or not self._reads_visible(found[0], current_identity()):
            raise ToolNotFoundError(f'тул «{name}» не зарегистрирован')
        return self._info(found[0])

    @atomic_operation('tools.get_group_info')
    def kernel_get_group_info_atomic(self, group):
        identity = current_identity()
        members = [tool for key, tool in self._registry.items()
                   if tool.group == group and self._reads_visible(tool, identity)]
        if not members:
            raise ToolNotFoundError(f'группа тулов «{group}» пуста или не существует')
        description = dict(ADDITIONAL_TOOLS_DESCRIPTION) if group == ADDITIONAL_TOOLS_GROUP else None
        return GroupInfo(group, description, tuple(self._info(t) for t in members if not t.required),
                         tuple(self._info(t) for t in members if t.required))

    @atomic_operation('tools.find_current_tool')
    def kernel_find_current_tool_atomic(self):
        """Имя тула, чьё тело сейчас исполняется (ближайший кадр «тело тула»), или `None`."""
        frame = self._current_tool_frame()
        return frame.entity if frame is not None else None

    @atomic_operation('tools.get_execution_lifetime')
    def kernel_get_execution_lifetime_atomic(self):
        """Время жизни ближайшего тела в контексте действия или None вне тела."""
        current = _current_lifetime.get()
        if current is not None and current[0] is self._current_tool_frame():
            return current[1]
        return None

    @atomic_operation('tools.get_current_activity')
    def kernel_get_current_activity_atomic(self):
        """Живая инструментальная активность текущего тела тула (арх 020 §4; приложение к ТЗ 1.10 §8)."""
        frame = self._current_tool_frame()
        if frame is None:
            raise NotInToolBodyError('kernel_get_current_activity_atomic() вне тела тула: в контексте действия нет '
                                     'кадра «тело тула»')
        return self._activities.kernel_get_activity_atomic(frame.activity)

    @staticmethod
    def _current_tool_frame():
        for frame in reversed(action_context_snapshot()):
            if frame.kind == FRAME_TOOL_BODY:
                return frame
        return None

    @atomic_operation('tools.get_running')
    def kernel_get_running_tools_atomic(self):
        return tuple(execution.snapshot() for execution in self._executions.values_snapshot())

    # --- швы менеджера активностей (под замком ядра) ---

    def feed_texts(self):
        return texts.pick(texts.FIRST_MESSAGE, self._language())

    def secret_placeholder(self):
        return texts.pick(texts.SECRET_PLACEHOLDER, self._language())

    def secret_names_of(self, tool_name):
        """Секретные аргументы тула по регистрации (заглушка нагрузки в `masked_pairs`); не зарегистрирован — пусто."""
        found = self._lookup(tool_name, include_aliases=True)
        return found[0].secret_names if found is not None else frozenset()

    def resolve_for_launch(self, name):
        """Тул для создания инструментальной активности: есть, виден вызывающему, не удаляется, включён."""
        found = self._lookup(name, include_aliases=True)
        if found is None or not self._visible(found[0], current_identity()):
            raise ToolNotFoundError(f'тул «{name}» не зарегистрирован — инструментальная активность не создаётся')
        tool = found[0]
        state = self._state_of(tool.name)
        if state is None or state.deleting:
            raise ToolDeletingError(f'тул «{tool.name}» удаляется: новые вызовы отклонены')
        if not state.enabled:
            raise ToolDisabledError(f'тул «{tool.name}» отключён (kernel_set_tool_enabled_atomic)')
        return tool

    def resolve_root_tool(self, name):
        """Тул для корневой комнаты (§4а): как для запуска, и вдобавок не комнатный — корневая комнаты не комната."""
        tool = self.resolve_for_launch(name)
        if tool.is_room_tool:
            raise ToolArgumentsError(f'тул «{tool.name}» — комнатный: корневой активностью комнаты комната быть не может')
        return tool

    @staticmethod
    def check_call_arguments(tool, arguments):
        """Формальная проверка аргументов вызова по схеме регистрации (приложение к ТЗ 1.10 §3, §10); нагрузка под
        `tool` — только у тула высшего порядка, у комнатного тула с корнем-тулом обязательна (§4а)."""
        given = {}
        for name, value in arguments:
            if name == PAYLOAD_ARGUMENT:
                if not tool.wraps_next_call:
                    raise ToolArgumentsError(f'тул «{tool.name}»: нагрузка следующего вызова не принимается — тул не '
                                             f'высшего порядка (wraps_next_call)')
                given[PAYLOAD_ARGUMENT] = value
                continue
            argument = tool.argument(name.casefold())
            if argument is None:
                raise ToolArgumentsError(f'тул «{tool.name}»: неизвестный аргумент «{name}»')
            if argument.kind == TEXT and not isinstance(value, str):
                raise ToolArgumentsError(f'тул «{tool.name}»: аргумент «{name}» — текст, получены вложения')
            if argument.kind == CHUNKS and isinstance(value, str):
                raise ToolArgumentsError(f'тул «{tool.name}»: аргумент «{name}» — вложения, получен текст')
            given[argument.name] = value
        for argument in tool.arguments:
            if not argument.optional and argument.name not in given:
                raise ToolArgumentsError(f'тул «{tool.name}»: обязательный аргумент «{argument.name}» не передан')
        if isinstance(tool.room_root, RoomToolRootCreateParameters) and PAYLOAD_ARGUMENT not in given:
            raise ToolArgumentsError(f'комнатный тул «{tool.name}»: корень-тул берётся из следующего вызова, а нагрузки '
                                     f'под «{PAYLOAD_ARGUMENT}» нет')
        return given

    @staticmethod
    def with_defaults(tool, params):
        """Параметры запуска с умолчаниями (ТЗ `TZ_kernel_settings_live` К2): необязательный аргумент с умолчанием,
        не переданный вызовом (имя без регистра), дописывается в конец пар — дальше он идёт в запись активности,
        первое сообщение и тело как переданный. Переданное значение не трогается."""
        given = {name.casefold() for name, _value in params.arguments}
        missing = tuple((argument.name, argument.default) for argument in tool.arguments
                        if argument.default is not None and argument.name not in given)
        if not missing:
            return params
        return dataclasses.replace(params, arguments=tuple(params.arguments) + missing)

    def masked_arguments(self, tool, arguments):
        """Аргументы для записи активности и первого сообщения: секреты — заглушкой по регистрации (`masked_pairs`)."""
        return self.masked_pairs(tool.secret_names, arguments)

    def masked_pairs(self, secret_names, arguments):
        """Пары вызова с заглушками секретов: на этом уровне — по `secret_names` (имя без регистра, как в схеме), у
        нагрузки под `tool` — по регистрации её тула, на любую глубину цепочки (незарегистрированный — как есть)."""
        placeholder = self.secret_placeholder()
        out = []
        for name, value in arguments:
            if name == PAYLOAD_ARGUMENT and isinstance(value, ToolLaunchParams):
                inner = self.masked_pairs(self.secret_names_of(value.tool_name), value.arguments)
                out.append((name, dataclasses.replace(value, arguments=inner)))
                continue
            out.append((name, placeholder if name.casefold() in secret_names and isinstance(value, str) else value))
        return tuple(out)

    def room_call_parameters(self, tool, params, select_isolation=True):
        """Вызов комнатного тула (§4а): аргументы по схеме → `(корень, изоляция, аргументы)`. Корень — нагрузка под
        `tool` (с функцией-проверкой вызывающего, если была) у корня-тула, `None` у корня-агента; изоляция — из
        объявленного аргумента, обязана быть среди разрешённых регистрацией; не указана — первая разрешённая (ТЗ 1.14
        §1 п.10); аргументы — настоящие значения по именам регистрации (для функции настройки корневой).
        `select_isolation=False` — заказ, пришедший ребёнку: комната у него своя, локальная, режим не выбирается."""
        given = self.check_call_arguments(tool, params.arguments)
        root = tool.room_root
        allowed = allowed_isolations(root)
        isolation = ISOLATIONS[0] if not select_isolation else allowed[0]
        if select_isolation and root.isolation_argument is not None and root.isolation_argument in given:
            isolation = given[root.isolation_argument]
            if isolation not in ISOLATIONS:
                raise ToolArgumentsError(f'комнатный тул «{tool.name}»: режим изоляции — один из {ISOLATIONS}, '
                                         f'получено {isolation!r}')
            if isolation not in allowed:
                raise ToolArgumentsError(f'комнатный тул «{tool.name}»: режим изоляции «{isolation}» не разрешён '
                                         f'регистрацией (разрешены: {", ".join(allowed)})')
        payload = None
        if isinstance(root, RoomToolRootCreateParameters):
            payload = given[PAYLOAD_ARGUMENT]
            if params.launch_check is not None:
                payload = dataclasses.replace(payload, launch_check=params.launch_check)
        return payload, isolation, given

    def on_tool_activity_created(self, activity, tool, params, caller, body=None):
        """Шаги 3–4 из 020 §2: запись исполнения и задача-обвязка (постановка из атомарной операции легальна). `body` —
        тело после события «перед созданием» (подписчик вправе подменить, Я2 ТЗ `module_compress`); нет — тело тула."""
        real = self.check_call_arguments(tool, params.arguments)
        execution = Execution(activity.id, tool, tool.name, tool.owner, activity.room_id, caller, params.launch_check,
                              tool.body if body is None else body, real, tool.external, self._effective_timeout(tool))
        self._register_execution(execution)

    def on_room_created(self, room, spawner, caller, launch_check=None, deferred_arguments=None, body=None):
        """Тело-ждун комнаты — единственное тело, принадлежащее ядру (арх 030 §1): исполняется под именем, владельцем
        и таймаутом породившего комнатного тула (`spawner`); у комнаты от программной двери тула нет — имени и
        владельца нет, таймаут вечный. Функция-проверка корня-агента — здесь; настройка корневой при ней отложена до
        её успеха (§4а)."""
        execution = Execution(room.id, spawner, room.tool_name, room.tool_owner, room.room_id, caller, launch_check,
                              body if body is not None else self._room_waiter_async, {'room_id': room.id}, False,
                              self._effective_timeout(spawner) if spawner is not None else 0, is_waiter=True)
        if deferred_arguments is not None:
            execution.deferred_configure = (spawner, deferred_arguments)
        self._register_execution(execution)

    def configure_room_root(self, room, root, spawner, arguments):
        """Функция настройки корневой-агента под замком (§4а): кадр `module_function` модуля-регистратора (мета и
        авторство — его), настоящие аргументы вызова; после возврата корневая обязана быть жива. Вернуть
        `(замечание, текст ошибки)` — `(None, None)` при успехе."""
        language = self._language()
        name = spawner.name
        with frame_scope(ActionFrame(kind=FRAME_MODULE_FUNCTION, module=spawner.owner, entity=name)):
            try:
                accepted = bool(spawner.room_root.configure(root, **arguments))
            except Exception as error:
                error_text = f'{type(error).__name__}: {error}'
                self._report(error, ErrorKind.ROOM_CONFIGURE_ERROR, spawner.owner,
                             f'функция настройки корневой комнатного тула «{name}» (комната {room.id.value})',
                             'tools.room_configure_error')
                return self._room_note(texts.ROOM_CONFIGURE_ERROR, language, room, name=name, error=error_text), error_text
        if not self._activities.kernel_activity_exists_atomic(root.id):
            return (self._room_note(texts.ROOM_ROOT_DELETED, language, room, name=name),
                    'root activity deleted by the configure function')
        if not accepted:
            return (self._room_note(texts.ROOM_CONFIGURE_REFUSED, language, room, name=name),
                    'root configuration refused by the room tool')
        return None, None

    def finish_stillborn_room(self, room, message, error_text):
        """Комната, не пережившая настройку корневой в операции своего создания (§4а): замечание в ленту, событие
        «завершила исполнение» с исходом «ошибка», снос — записи исполнения у неё не было и не будет."""
        self._finish_live(room, room.tool_name, room.room_id, None, OUTCOME_ERROR, message, error_text)

    def _report(self, error, kind, culprit, where, fallback_code):
        """Доклад ошибки кода модуля воронкой (080 §2 п.1): исход тула и так «ошибка» — продолжать или нет, здесь
        не решается (вызывающего у обвязки нет). Ядро без воронки — оповещение `fallback_code`, как до неё."""
        if self._kernel.errors_or_none is not None:
            report_boundary(self._kernel, error, kind, culprit=culprit, where=where)
        elif fallback_code is not None:
            self._notify(SEVERITY_ERROR, fallback_code, f'{where}, модуль «{culprit}»: {type(error).__name__}: {error}')

    @staticmethod
    def _room_note(bank, language, room, **values):
        return Message((TextChunk(texts.pick(bank, language).format(**values)),), author=room.id)

    def _register_execution(self, execution):
        execution.started = system_acts.local_datetime()
        self._executions.set(execution.activity_id, execution)
        execution.handle = TaskHandle(f'tools.body:{execution.tool_name}',
                                      lambda handle: self._task_done(execution, handle), handles_failure=True)
        # Цикла ещё нет — дверь ядра копит до сигнала; работает без сигнала — прицепляет и шумит (070 §2 шаг 7).
        schedule_or_defer_detached_kernel_task(self._kernel, execution.handle, self._run_async, (execution,), reason=f'запуске «{self._display_name(execution, self._language())}»')

    def _task_done(self, execution, handle):
        """Задача-обвязка завершилась, а запись исполнения жива: отмена прилетела до первой строки обвязки (снос
        активности сразу после постановки) или обвязка упала сама — финал доводится отсюда, а падение — громко."""
        execution.lifetime._ended.set(True)
        try:
            self._finish_task_record(execution, handle)
        finally:
            if self._kernel.is_alive() and not self._kernel.is_shutting_down():
                self._events.kernel_emit_lazy_non_atomic(TOOL_EXECUTION_ENDED, lambda: ExecutionEndedPayload(
                    activity_id=execution.activity_id, execution_number=execution.lifetime.number))

    def _finish_task_record(self, execution, handle):
        if not self._kernel.is_alive() or not self._owns_record(execution):
            return
        error = handle.error
        if error is not None and not isinstance(error, asyncio.CancelledError):
            self._notify(SEVERITY_ERROR, 'tools.harness_failed',
                         f'обвязка тула «{execution.tool_name}» ({execution.activity_id.value}) упала: '
                         f'{type(error).__name__}: {error}; активность завершается принудительно')
        execution.stage = STAGE_FINISHING
        if execution.stop_reason is None:
            execution.stop_reason = STOP_CANCELLED
        self._finish_atomic(execution, OUTCOME_STOPPED,
                            self._stop_note(execution, execution.stop_reason, self._language()),
                            None if error is None else f'{type(error).__name__}: {error}')

    def _owns_record(self, execution):
        """Запись реестра под этим идентификатором — именно это исполнение: умирающее исполнение, чью запись сменило
        воскрешённое из снимка (1.15в), финала не делает — активность под тем же идентификатором уже другая."""
        found, current = self._executions.try_get(execution.activity_id)
        return found and current is execution

    def on_activity_deleted(self, activity):
        """Активность снята с реестра (любой дорогой): работающее тело останавливается, ожидающие будятся."""
        found, execution = self._executions.try_get(activity.id)
        if found and execution.stop_reason is None and execution.stage != STAGE_FINISHING:
            execution.stop_reason = STOP_DELETED
            self._cancel_task(execution)
        self._poke()

    def cancel_execution(self, activity_id, reason):
        found, execution = self._executions.try_get(activity_id)
        if found and execution.stop_reason is None:
            execution.stop_reason = reason
            self._cancel_task(execution)

    def execution_exists(self, activity_id):
        return self._executions.contains(activity_id)

    async def wait_execution_gone_async(self, activity_id):
        while self._executions.contains(activity_id):
            if not self._kernel.is_alive():
                return
            await self._changes.try_wait_for(self._quantum_value())

    @staticmethod
    def _cancel_task(execution):
        """Штатная отмена тела из любого потока (`TaskHandle.cancel`); задачи ещё или уже нет — ничего."""
        if execution.handle is not None:
            execution.handle.cancel()

    def _poke(self):
        """Разбудить ожидающих изменений исполнений (из любого потока — в поток цикла); цикла нет — ждать некому."""
        loop = self._kernel.event_loop
        if loop is not None:
            self._changes.set_from_thread(loop)

    # --- обвязка (вне замка) ---

    async def _run_async(self, execution):
        """Задача-обвязка (арх 020 §2; записка §5.2): кадр, скоуп актов, функция-проверка, тело, финал."""
        if execution.stop_reason is not None:
            self._finish_atomic(execution, OUTCOME_STOPPED, None, None)
            return
        frame = ActionFrame(kind=FRAME_TOOL_BODY, module=execution.owner, activity=execution.activity_id,
                            room=execution.room_id,
                            entity=execution.tool_name)
        _current_lifetime.set((frame, execution.lifetime))  # отдельная задача исполнения
        outcome, message, error_text = OUTCOME_VOID, None, None
        language = self._language()
        name = self._display_name(execution, language)
        try:
            if execution.holds_on_pause and self._kernel.globals.kernel_is_world_paused_atomic():
                # Строгая пауза (арх 020; вердикт 3 ТЗ 1.15з): тул, родившийся на паузе, не начинает работать до
                # снятия; ожидание отменяемо — снос и отмена проходят сквозь паузу штатным финалом «остановлен».
                execution.stage = STAGE_WAITING_RESUME
                await self._kernel.globals.kernel_wait_world_resumed_async(
                    functools.partial(self._closed_while_held, execution))
            with frame_scope(frame), allowed_acts_scope(('*',) if execution.external else ()):
                allowed = True
                if execution.launch_check is not None:
                    execution.stage = STAGE_CHECKING
                    with frame_scope(ActionFrame(kind=FRAME_MODULE_FUNCTION, module=execution.caller,
                                                 entity='launch_check')), unrestricted_acts_scope():
                        try:
                            allowed = bool(await execution.launch_check())
                        except asyncio.CancelledError:
                            raise
                        except Exception as error:
                            allowed = False
                            error_text = f'{type(error).__name__}: {error}'
                            message = self._note(texts.LAUNCH_CHECK_ERROR, language, execution,
                                                 name=name, error=error_text)
                            self._report(error, ErrorKind.TOOL_LAUNCH_CHECK_ERROR, execution.caller,
                                         f'проверка перед запуском тула «{name}» (активность '
                                         f'{execution.activity_id.value})', None)
                    if not allowed and message is None:
                        message = self._note(texts.LAUNCH_REFUSED, language, execution, name=name)
                        error_text = 'launch refused by the pre-launch check'
                if allowed and execution.deferred_configure is not None:
                    message, error_text = self._activities.kernel_configure_room_root_atomic(
                        execution.activity_id, *execution.deferred_configure)
                    execution.deferred_configure = None
                    allowed = message is None
                if allowed:
                    execution.stage = STAGE_RUNNING
                    try:
                        result = await execution.body(**execution.real_arguments)
                    except asyncio.CancelledError:
                        raise
                    except ToolFailedError as error:
                        outcome, message, error_text = self._failed(error, execution, name, language)
                    except RestoredBodyError as error:
                        # Тело ядра при воскрешении из снимка (владелец не найден, проверка не возвращена): штатный
                        # финал с исходом «ошибка» и замечанием, без оповещения о падении тела модуля.
                        outcome = OUTCOME_ERROR
                        error_text = str(error)
                        message = self._message(error_text, execution)
                    except Exception as error:
                        outcome = OUTCOME_ERROR
                        error_text = f'{type(error).__name__}: {error}'
                        message = self._note(texts.BODY_ERROR, language, execution, name=name, error=error_text)
                        self._report(error, ErrorKind.TOOL_BODY_ERROR, execution.owner,
                                     f'тело тула «{name}» (активность {execution.activity_id.value})',
                                     'tools.body_error')
                    else:
                        outcome, message, error_text = self._result(execution, result, language)
                else:
                    outcome = OUTCOME_ERROR
        except (asyncio.CancelledError, _HeldToolClosed):
            outcome = OUTCOME_STOPPED
            reason = execution.stop_reason or STOP_CANCELLED
            execution.stop_reason = reason
            if reason == STOP_SHUTDOWN or not self._kernel.is_alive():
                execution.stage = STAGE_FINISHING
                self._executions.try_remove(execution.activity_id)
                return                                  # ядро завершается: финала нет, писать некуда и нечем
            message = self._stop_note(execution, reason, language)
        finally:
            execution.stage = STAGE_FINISHING
        self._finish_atomic(execution, outcome, message, error_text)

    def _failed(self, error, execution, name, language):
        """Штатный отказ тела со своим кодом (`ToolFailedError`): исход «ошибка», в ленту — текст тела, код — в запись
        исполнения (оттуда в событие финала), оповещение с кодом и уровнем от имени модуля-владельца. Код не с
        именем владельца или уровень не из разрешённых — поломка тела: замечание и доклад `tool_body_error`."""
        code, text = error.code, error.text
        owner = str(execution.owner)
        if (not isinstance(code, str) or code.split('.', 1)[0].casefold() != owner or code.count('.') < 1
                or code.endswith('.') or error.severity not in ToolFailedError.SEVERITIES
                or not isinstance(text, str) or not text.strip()):
            error_text = (f'ToolFailedError не по форме: код {code!r} (нужно «{owner}.событие»), уровень '
                          f'{error.severity!r}, текст {"пуст" if not isinstance(text, str) or not text.strip() else "есть"}')
            self._report(ValueError(error_text), ErrorKind.TOOL_BODY_ERROR, execution.owner,
                         f'тело тула «{name}» (активность {execution.activity_id.value})', 'tools.body_error')
            return OUTCOME_ERROR, self._note(texts.BODY_ERROR, language, execution, name=name, error=error_text), \
                error_text
        execution.error_code = code
        notice = error.notice if isinstance(error.notice, str) and error.notice else (
            f'тул «{name}» (активность {execution.activity_id.value}): {code}')
        self._kernel.notifications.kernel_notify_atomic(error.severity, code, notice, source=execution.owner)
        return OUTCOME_ERROR, self._message(text, execution), text

    def _closed_while_held(self, execution):
        """Прерыватель ожидания снятия у удержанного тела: дверь тула закрыта (удаление с ожиданием, выгрузка) —
        отказ; иначе `None` — ждать дальше. Проверяется на входе и каждый период опроса паузы."""
        state = self._state_of(execution.tool_name) if execution.tool_name is not None else None
        if state is not None and state.gate.closed:
            return _HeldToolClosed(f'тул «{execution.tool_name}» удаляется, пока его тело ждёт снятия паузы')
        return None

    @staticmethod
    def _display_name(execution, language):
        """Имя для замечаний: имя тула; у комнаты без тула — слово из банка."""
        return execution.tool_name if execution.tool_name is not None else texts.pick(texts.NAMELESS_ROOM, language)

    def _stop_note(self, execution, reason, language):
        """Замечание в ленту об остановке по причине: таймаут (банк или свой текст тула), выгрузка, отмена;
        при удалении снаружи — ничего (писать некуда)."""
        name = self._display_name(execution, language)
        if reason == STOP_TIMEOUT:
            self._variant += 1
            if execution.tool is not None and execution.tool.timeout_text is not None:
                return self._message(texts.pick(execution.tool.timeout_text, language), execution)
            return self._message(texts.timeout_text(language, name, execution.timeout, self._variant), execution)
        if reason == STOP_UNLOADED:
            return self._note(texts.UNLOADED, language, execution, name=name)
        if reason == STOP_CANCELLED:
            return self._note(texts.INTERRUPTED, language, execution, name=name)
        return None

    @staticmethod
    def _message(text, execution):
        return Message((TextChunk(text),), author=execution.activity_id)

    def _note(self, bank, language, execution, **values):
        return self._message(texts.pick(bank, language).format(**values), execution)

    def _result(self, execution, result, language):
        """Исход тела: `None` — void; строка, чанк, кортеж строк и чанков, `Message` — финальное сообщение."""
        if result is None:
            return OUTCOME_VOID, None, None
        if isinstance(result, Message):
            if result.author is None:
                result._set('_author', execution.activity_id)
            return OUTCOME_RESULT, result, None
        if isinstance(result, str):
            return OUTCOME_RESULT, self._message(result, execution), None
        if isinstance(result, Chunk):
            return OUTCOME_RESULT, Message((result,), author=execution.activity_id), None
        if isinstance(result, (tuple, list)) and result and all(isinstance(item, (str, Chunk)) for item in result):
            chunks = tuple(TextChunk(item) if isinstance(item, str) else item for item in result)
            return OUTCOME_RESULT, Message(chunks, author=execution.activity_id), None
        error_text = f'unsupported result type {type(result).__name__}'
        return OUTCOME_ERROR, self._note(texts.BAD_RESULT, language, execution, name=execution.tool_name,
                                         type=type(result).__name__), error_text

    @atomic_operation('tools.finish')
    def _finish_atomic(self, execution, outcome, message, error_text):
        """Финал одной атомарной операцией (арх 020 §2 шаги 3–6): активность жива — финальное сообщение, событие
        «завершила исполнение», удаление внутренней дверью; активности нет — событие «тело завершилось после
        удаления» и оповещение (не для ждуна). Запись исполнения снимается, ожидающие будятся."""
        if not self._kernel.is_alive() or not self._owns_record(execution):
            return
        activity_id = execution.activity_id
        activity = self._activities.kernel_find_activity_atomic(activity_id)
        if activity is not None:
            self._executions.try_remove(activity_id)
            self._finish_live(activity, execution.tool_name, execution.room_id, execution.stop_reason, outcome,
                              message, error_text, execution.error_code)
        else:
            self._executions.try_remove(activity_id)
            self._events.kernel_emit_lazy_atomic(TOOL_BODY_FINISHED_AFTER_DELETE, lambda: ToolFinishedPayload(
                activity_id=activity_id, tool_name=execution.tool_name, room_id=execution.room_id, outcome=outcome,
                stop_reason=execution.stop_reason, error_text=error_text, error_code=execution.error_code))
            if not execution.is_waiter:
                self._notify(SEVERITY_WARNING, 'tools.body_finished_after_delete',
                             f'тело тула «{execution.tool_name}» (активность {activity_id.value}) завершилось после '
                             f'того, как активность была удалена снаружи (исход {outcome}); результат никуда не записан')
            self._poke()

    def _finish_live(self, activity, tool_name, room_id, stop_reason, outcome, message, error_text, error_code=None):
        """Финал живой активности (арх 020 §2 шаги 3–6): финальное сообщение, событие «завершила исполнение»,
        удаление внутренней дверью (у комнаты — снос). Корневая комнаты (концепт 030; ТЗ 2.4 часть I) — финал
        комнаты той же операцией, в порядке: снос жильцов при живой корневой → её финальное сообщение (последнее в
        общей ленте по построению) → события «завершила исполнение» корневой и комнаты → удаление корневой и
        комнаты одним сносом. Запись ждуна снимается здесь: его тело, проснувшись, финала уже не делает."""
        activities = self._activities
        room = None
        if activity.is_root and not isinstance(activity, RoomActivity):
            room = activities.kernel_find_activity_atomic(activity.room_id)
        if room is not None:
            activities.kernel_delete_room_contents_atomic(room.id)
        if message is not None:
            activities.kernel_place_message_atomic(activity.id, message)
        try:
            # Сбой обработчика — общее правило 080 §2 у менеджера событий (доклад; в строгом режиме исключение летит
            # сюда); активность завершается в любом случае — бессмертной она не остаётся.
            self._events.kernel_emit_lazy_atomic(TOOL_FINISHED, lambda: ToolFinishedPayload(
                activity_id=activity.id, tool_name=tool_name, room_id=room_id, outcome=outcome,
                stop_reason=stop_reason, error_text=error_text, error_code=error_code))
            if room is not None:
                self._executions.try_remove(room.id)
                self._events.kernel_emit_lazy_atomic(TOOL_FINISHED, lambda: ToolFinishedPayload(
                    activity_id=room.id, tool_name=room.tool_name, room_id=room.room_id, outcome=OUTCOME_VOID,
                    stop_reason=None, error_text=None))
        finally:
            activities.kernel_finish_activity_atomic(activity.id)
            self._poke()

    async def _room_waiter_async(self, room_id):
        """Тело-ждун комнаты (арх 030 §1): ждать смерти корневой по Правилу 3 и вернуть void. Комната умирает в
        финале корневой — к возврату ждуна его записи уже нет, финала у него не будет."""
        activities = self._activities
        root_id = activities.kernel_get_activity_atomic(room_id).root_id
        await activities.kernel_wait_activity_gone_async(root_id, self._quantum_value())
        return None

    # --- таймауты (арх 044 §7б) ---

    async def _tick_async(self, woken):
        if self._kernel.globals.kernel_is_world_paused_atomic():
            return
        for execution in self._executions.values_snapshot():
            # Таймаут — время работы тела: не запущенные циклом, ждущие снятия паузы и проходящие проверку перед
            # запуском (права, ответ человека) его не тратят (решение владельца 09.11).
            if (execution.timeout == 0 or execution.stop_reason is not None
                    or execution.stage in (STAGE_WAITING_LOOP, STAGE_WAITING_RESUME, STAGE_CHECKING)):
                continue
            execution.elapsed_ticks += 1
            # Счётчик — в тактах тикера; дедлайн — таймаут в секундах, переведённый в такты (1 Гц: такт = секунда).
            if execution.elapsed_ticks * self._tick >= execution.timeout:
                execution.stop_reason = STOP_TIMEOUT
                self._cancel_task(execution)

    def _tick_failed(self, error):
        self._notify(SEVERITY_ERROR, 'tools.timeout_tick_failed', f'такт тикера таймаутов упал: {error!r}')

    # --- снимки (интерфейс; заход 1.15) ---

    def timeout_counters(self):
        """Состояние ядра в кадре снимка (арх 044 §7б; 1.15б): счётчики таймаутов по исполняемым тулам —
        `((id активности, тактов), …)`; внутренний шов для подсистемы снимков, под замком ядра."""
        return tuple((execution.activity_id, execution.elapsed_ticks) for execution in self._executions.values_snapshot()
                     if execution.timeout)

    @atomic_operation('tools.restore_execution')
    def kernel_restore_execution_atomic(self, activity, body, launch_check, elapsed_ticks, kernel_body=False):
        """Воскрешение исполнения влитой из снимка инструментальной активности (1.15в; записка §8.4; арх 090 §3) —
        только ядру (`KERNEL_ONLY_DOORS`): запись исполнения под именем и владельцем из записи активности (тул может
        быть не зарегистрирован — тогда без тула, без флага внешнего взаимодействия и с вечным таймаутом), тело —
        готовая функция-корутина без аргументов (у комнаты — `None`: ждун ядра; у удалённой оболочки — тело удалённой
        комнаты подсистемы комнат либо обрыв, 1.15д, с именованным аргументом `room_id`), функция-проверка —
        возвращённая событием, счётчик таймаута — из состояния ядра в кадре. Задача-обвязка ставится из
        отсоединённого контекста без кадра вливания — внутри тела `kernel_is_snapshot_loading_atomic()` ложь.
        `kernel_body` — тело дало ядро (обрыв воскрешения): на паузе его запуск не держится (ТЗ 1.15з, вердикт 8)."""
        if not isinstance(activity, ToolActivity):
            raise TypeError(f'воскрешается инструментальная активность, получено {type(activity).__name__}')
        found, current = self._executions.try_get(activity.id)
        if found and current.stop_reason is None:
            raise ExecutionAliveError(f'у активности {activity.id.value} уже есть живая запись исполнения: воскрешать нечего')
        # Умирающая запись прежней активности с тем же идентификатором (предочистка при замещении: тело отменено,
        # финал обвязки ещё впереди) сменяется новой; её финал увидит чужую запись и ничего не сделает.
        found = self._lookup(activity.tool_name) if activity.tool_name is not None else None
        tool = found[0] if found is not None else None
        caller = activity.tool_owner if activity.tool_owner is not None else current_identity()
        with acting_as_kernel_scope('tools.restore_execution'):
            if isinstance(activity, RoomActivity):
                if body is not None and not inspect.iscoroutinefunction(body):
                    raise TypeError('тело воскрешённой удалённой комнаты — функция-корутина с аргументом room_id')
                self.on_room_created(activity, tool, caller, launch_check, body=body)
            else:
                if not inspect.iscoroutinefunction(body):
                    raise TypeError('тело воскрешённой активности — функция-корутина без аргументов')
                execution = Execution(activity.id, tool, activity.tool_name, activity.tool_owner, activity.room_id,
                                      caller, launch_check, body, {}, tool.external if tool is not None else False,
                                      self._effective_timeout(tool) if tool is not None else 0, kernel_body=kernel_body)
                self._register_execution(execution)
        found, execution = self._executions.try_get(activity.id)
        execution.elapsed_ticks = int(elapsed_ticks)
        return None

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update({'tools': self._registry.size(), 'aliases': self._aliases.size(),
                         'running': self._executions.size(), 'pending': self._kernel.deferred_tasks_count()})
        return snapshot
