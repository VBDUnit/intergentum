# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль подключения внешних тулов MCP — `mcp_tools` (арх `architecture_module_mcp_tools.md`; ТЗ модуля).

Читает конфиги серверов MCP всех общепринятых форматов, поднимает серверы и регистрирует их тулы как обычные тулы
системы — аватары. Протокол — либа `mcpwire` (оригинал здесь, `lib/mcpwire/`); транспорт — акты ядра. Утверждение
`mcp_tools.json_asserts` проверяет переданные аватару JSON-аргументы. Серверы поднимаются по «все модули загружены»:
подъём — асинхронный ввод-вывод, в `init` ему не место. Аватары динамически регистрирует шаг `_register_avatar`,
который менеджер серверов зовёт после опроса сервера (регистрация живёт в `main.py` и тогда, когда она по ходу).
Состояния модуля в кадре снимка нет (арх §4): серверы и сессии — свойства живого процесса.
"""
from modules.mcp_tools import schema, snapshot, state, texts
from modules.mcp_tools.assertions import json_value
from modules.mcp_tools.public import events, skill

ALL_MODULES_LOADED = 'all_modules_loaded_atomic'
META_CHANGED = 'after_kernel_change_message_meta_atomic'
SETTINGS_CHANGED = 'module_settings_changed_atomic'
ROOM_CREATED = 'after_kernel_create_agent_room_atomic'
SNAPSHOT_LOADED = 'snapshot_loaded_atomic'
TOOL_REGISTERED = 'after_kernel_register_tool_atomic'
TOOL_UPDATED = 'after_kernel_update_tool_atomic'
TOOL_ACTIVITY_CREATED = 'after_kernel_create_tool_activity_atomic'
TOOL_ROOM_CREATED = 'after_kernel_create_tool_room_atomic'
ACTIVITY_DELETED = 'after_kernel_delete_activity_atomic'


def _settings(ctx):
    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.McpToolsSettings))


def _configs(ctx):
    from modules.mcp_tools.configs import adapters, loading
    from modules.mcp_tools.servers.manager import McpServerManager
    state.ADAPTERS = adapters.build_registry(ctx.kernel_load_yaml_non_atomic)
    state.MANAGER = McpServerManager(ctx, state.SETTINGS, _register_avatar, texts.text)
    state.MANAGER.configure(loading.read_configs(ctx, state.ADAPTERS, loading.config_files(state.SETTINGS)))


def _register_avatar(plan, timeout):
    """Зарегистрировать аватар по сведениям MCP-тула (`AvatarPlan`) каскадом имён (арх §7).
    Имя, заданное человеком (своё имя, префикс сервера), — единственное: занято — ошибка конфига. Автоматическое —
    по очереди `имя` → `mcp_имя` → `mcp_имя1` …; любой отказ гейта на очередном имени ведёт к следующему, последний —
    в доклад (имя длиннее потолка ядра так и отказывает на всех)."""
    from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
    from kernel.tools import ToolRegistrationError
    from modules.mcp_tools.avatars import body, naming
    ctx = state.CTX
    names, by_person = naming.candidates(plan.server, plan.mcp_name, state.SETTINGS)
    reason = None
    for name in names:
        if ctx.kernel_find_tool_atomic(name, True) is not None:
            reason = f'имя {name!r} занято'
            continue
        try:
            prepared = ctx.kernel_prepare_tool_description_non_atomic(name, plan.description, plan.arguments,
                                                                        literal=True)
            with state.MANAGER.registering_avatar(name, plan):
                ctx.kernel_register_tool_atomic(name, body.body, prepared, prepared.arguments,
                                                group=plan.group, external=True, meta=plan.meta(name),
                                                required=plan.required, default_timeout=timeout)
        except ToolRegistrationError as error:
            reason = str(error)
            continue
        return None
    if by_person:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'mcp_tools.config_error',
                                 f'сервер {plan.server!r}, тул {plan.mcp_name!r}: имя из настроек не регистрируется: '
                                 f'{reason}')
    else:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'mcp_tools.tool_skipped',
                                 f'сервер {plan.server!r}, тул {plan.mcp_name!r}: не зарегистрирован: {reason}')
    return None


def _subscriptions(ctx):
    from kernel.events import FORM_ASYNC_TASK, FORM_SYNC
    from modules.mcp_tools.feedback import sampling
    from modules.mcp_tools.handlers import lifecycle, settings, snapshots
    state.SUBSCRIPTIONS = (
        ctx.kernel_subscribe_atomic(META_CHANGED, sampling.on_meta_changed, FORM_SYNC, 0, ()),
        ctx.kernel_subscribe_atomic(ROOM_CREATED, snapshots.on_room_created, FORM_SYNC, 0, snapshots.EMITS),
        ctx.kernel_subscribe_atomic(SNAPSHOT_LOADED, snapshots.on_snapshot_loaded, FORM_SYNC, 0, snapshots.EMITS),
        ctx.kernel_subscribe_atomic(SETTINGS_CHANGED, settings.on_settings_changed, FORM_ASYNC_TASK, 0,
                                    settings.EMITS),
        ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, lifecycle.on_all_modules_loaded, FORM_ASYNC_TASK, 0,
                                    lifecycle.EMITS),
        ctx.kernel_subscribe_atomic(TOOL_REGISTERED, lifecycle.on_avatar_registered, FORM_SYNC),
        ctx.kernel_subscribe_atomic(TOOL_UPDATED, lifecycle.on_avatar_registered, FORM_SYNC),
        ctx.kernel_subscribe_atomic(TOOL_ACTIVITY_CREATED, lifecycle.on_tool_created, FORM_SYNC),
        ctx.kernel_subscribe_atomic(TOOL_ROOM_CREATED, lifecycle.on_tool_created, FORM_SYNC),
        ctx.kernel_subscribe_atomic(ACTIVITY_DELETED, lifecycle.on_tool_deleted, FORM_SYNC),
    )


def _watchers(ctx):
    from modules.mcp_tools.handlers import watch
    watch.rewatch(ctx)


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _configs(ctx)
    ctx.kernel_register_assertion_atomic(**json_value.DESCRIPTOR)
    for name, function, function_class, description in events.FUNCTIONS + skill.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, function_class)
    _subscriptions(ctx)
    _watchers(ctx)
    return None


async def prepare_unload_async(ctx):
    """Подготовка к выгрузке (арх 060; навык `acts` §3: завершающие асинхронные акты — здесь, `unload` синхронна):
    серверы останавливаются вежливо — закрыть вход, подождать, снять деревом, прибрать."""
    if state.OAUTH_FLOWS is not None:
        for flow in state.OAUTH_FLOWS.values_snapshot():
            flow.cancel()               # входы OAuth: ожидание возврата кончается
        found, receiver = state.OAUTH_SHARED.try_get('receiver')
        if found:
            await receiver.close_async()
    if state.MANAGER is not None:
        await state.MANAGER.shutdown_async()
    return None


def unload(ctx):
    from kernel.tools import ToolInUseError, ToolNotFoundError
    for watcher in state.WATCHERS:
        watcher.close()
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    for name, *_ in reversed(events.FUNCTIONS + skill.FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
    if state.MANAGER is not None:
        for avatar in reversed(state.MANAGER.avatars.values_snapshot()):
            try:
                ctx.kernel_delete_tool_atomic(avatar.name)
            except ToolInUseError:
                pass        # живое исполнение держит имя до своего конца — остаток снимет ядро по журналу
            except ToolNotFoundError:
                pass        # уже снят асинхронным удалением пропавшего MCP-тула
    ctx.kernel_delete_assertion_atomic(json_value.NAME)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return snapshot.tool_i_state(ctx, capture, tool_activity)


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return snapshot.tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list)


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return snapshot.tool_restore_body(ctx, tool_activity, i_state, p_states, load_params)
