# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль ролей — `roles` (арх `architecture_module_roles.md`; ТЗ 2.5).

Роли в системе не существует как сущности: модуль печатает в ленту агента прозу-инструкцию и сообщения-права на тулы,
и агент ведёт себя так, будто у него роль (концепт 110, «Роль — не сущность»). `init`: состояние → настройки →
утверждения → публичные функции (и пара публичного события `grants_changed`) → тулы → обработчики запросов
межкомнатных близнецов → подписки; `unload` — обратно. Своего состояния в кадре снимка нет: ролевые сообщения едут
лентами — функции состояния отдают `None`."""
from modules.roles import schema, state

#: Рождение агента — в том числе восстановленного при вливании снимка (доделка комнат `create_agent_room`).
AGENT_CREATED = ('after_kernel_create_agent_activity_atomic', 'after_kernel_create_agent_room_atomic')
SNAPSHOT_LOADING = 'snapshot_loading_atomic'
SNAPSHOT_LOADED = 'snapshot_loaded_atomic'


class RolesSettingsError(ValueError):
    """Значение настройки модуля ролей вне допустимых."""


def _settings(ctx):
    settings = ctx.kernel_get_module_settings_atomic(schema.RolesSettings)
    if settings.render.missing_policy not in schema.MISSING_POLICIES:
        raise RolesSettingsError(f'[render].missing_policy = {settings.render.missing_policy!r}: допустимо '
                                 f'{", ".join(schema.MISSING_POLICIES)}')
    from modules.roles.handlers import grants
    try:
        state.MARKERS = grants.parse_markers(settings.grants_changed.markers)
    except ValueError as error:
        raise RolesSettingsError(str(error)) from None
    state.SETTINGS = settings


def _assertions(ctx):
    from modules.roles.assertions import names, tunnel
    assertions = names.ASSERTIONS + tunnel.ASSERTIONS
    state.ASSERTIONS = tuple(name for name, *_ in assertions)
    for name, body, schema_, description, prose in assertions:
        ctx.kernel_register_assertion_atomic(name, body, schema_, True, description, prose=prose)


def _public_functions(ctx):
    from kernel.modules import FUNCTION_ATOMIC
    from modules.roles.public import api, events
    state.EVENTS = events.EventHub()
    functions = api.FUNCTIONS + tuple((name, function, FUNCTION_ATOMIC, description)
                                      for name, function, description in events.FUNCTIONS)
    state.PUBLIC = tuple(name for name, *_ in functions)
    for name, function, function_class, description in functions:
        ctx.kernel_register_public_function_atomic(name, function, description, function_class)


def _tools(ctx):
    from modules.roles.tools import agent_room, agents, roles
    names = []
    for descriptor, body in roles.TOOLS + agents.TOOLS:
        names.append(ctx.kernel_register_tool_atomic(body=body, **descriptor).name)
    names.append(ctx.kernel_register_agent_room_tool_atomic(**agent_room.TOOL).name)
    state.TOOLS = tuple(names)


def _request_handlers(ctx):
    from modules.roles.handlers import requests
    from modules.roles.tools.roles import ASSIGN_KIND, BLOCK_KIND, REVOKE_KIND, UNBLOCK_KIND
    state.REQUEST_HANDLERS = tuple(ctx.kernel_register_request_handler_atomic(kind, handler) for kind, handler in (
        (ASSIGN_KIND, requests.on_assign_request), (REVOKE_KIND, requests.on_revoke_request),
        (BLOCK_KIND, requests.on_block_request), (UNBLOCK_KIND, requests.on_unblock_request)))


def _subscriptions(ctx):
    from kernel.events import FORM_SYNC
    from modules.roles.tools import agent_room
    subscriptions = [ctx.kernel_subscribe_atomic(event, agent_room.on_agent_created, FORM_SYNC, 0)
                     for event in AGENT_CREATED]
    subscriptions.append(ctx.kernel_subscribe_atomic(SNAPSHOT_LOADING, agent_room.on_snapshot_loading, FORM_SYNC, 0))
    subscriptions.append(ctx.kernel_subscribe_atomic(SNAPSHOT_LOADED, agent_room.on_snapshot_loaded, FORM_SYNC, 0))
    subscriptions.extend(_grants_subscriptions(ctx))
    state.SUBSCRIPTIONS = tuple(subscriptions)


def _grants_subscriptions(ctx):
    """Источник `grants_changed` (арх §16): «после» добавлений и изменений лент, «перед» пачечными заменами."""
    from kernel.activities import MESSAGE_ADDED_EVENTS, MESSAGE_CHANGED_EVENTS
    from kernel.events import FORM_SYNC
    from modules.roles.handlers import grants
    after = tuple(dict.fromkeys(MESSAGE_ADDED_EVENTS + MESSAGE_CHANGED_EVENTS))
    return ([ctx.kernel_subscribe_atomic(event, grants.on_feed_changed, FORM_SYNC, 0) for event in after]
            + [ctx.kernel_subscribe_atomic(event, grants.on_pack_replacing, FORM_SYNC, 0)
               for event in grants.PACK_BEFORE_EVENTS])


def init(ctx):
    from modules.roles import tunnel_gc
    state.reset()
    tunnel_gc.reset()
    state.CTX = ctx
    _settings(ctx)
    _assertions(ctx)
    _public_functions(ctx)
    _tools(ctx)
    _request_handlers(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    from kernel.tools import ToolInUseError
    from modules.roles import tunnel_gc
    tunnel_gc.reset()
    for subscription in state.SUBSCRIPTIONS:
        ctx.kernel_unsubscribe_atomic(subscription)
    for handler in state.REQUEST_HANDLERS:
        ctx.kernel_unregister_request_handler_atomic(handler)
    for name in state.TOOLS:
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass                                         # живая порождённая активность: остаток снимет ядро по журналу
    for name in state.PUBLIC:
        ctx.kernel_unregister_public_function_atomic(name)
    for name in state.ASSERTIONS:
        ctx.kernel_delete_assertion_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    from modules.roles.tools import roles
    return roles.restart_body(tool_activity)
