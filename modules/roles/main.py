# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль ролей — `roles` (арх `architecture_module_roles.md`; ТЗ 2.5).

Роли в системе не существует как сущности: модуль печатает в ленту агента прозу-инструкцию и сообщения-права на тулы,
и агент ведёт себя так, будто у него роль (концепт 110, «Роль — не сущность»). `init`: состояние → настройки →
утверждения → публичные функции → тулы → обработчики запросов межкомнатных близнецов; `unload` — обратно. Своего состояния в кадре снимка нет: ролевые сообщения едут
лентами — функции состояния отдают `None`."""
from modules.roles import schema, state


class RolesSettingsError(ValueError):
    """Значение настройки модуля ролей вне допустимых."""


def _settings(ctx):
    settings = ctx.kernel_get_module_settings_atomic(schema.RolesSettings)
    if settings.render.missing_policy not in schema.MISSING_POLICIES:
        raise RolesSettingsError(f'[render].missing_policy = {settings.render.missing_policy!r}: допустимо '
                                 f'{", ".join(schema.MISSING_POLICIES)}')
    state.SETTINGS = settings


def _assertions(ctx):
    from modules.roles.assertions import names
    state.ASSERTIONS = tuple(name for name, *_ in names.ASSERTIONS)
    for name, body, schema_, description, prose in names.ASSERTIONS:
        ctx.kernel_register_assertion_atomic(name, body, schema_, True, description, prose=prose)


def _public_functions(ctx):
    from modules.roles.public import api
    state.PUBLIC = tuple(name for name, *_ in api.FUNCTIONS)
    for name, function, function_class, description in api.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, function_class)


def _tools(ctx):
    from modules.roles.tools import agents, roles
    names = []
    for descriptor, body in roles.TOOLS + agents.TOOLS:
        names.append(ctx.kernel_register_tool_atomic(body=body, **descriptor).name)
    state.TOOLS = tuple(names)


def _request_handlers(ctx):
    from modules.roles.handlers import requests
    from modules.roles.tools.roles import ASSIGN_KIND, REVOKE_KIND
    state.REQUEST_HANDLERS = tuple(ctx.kernel_register_request_handler_atomic(kind, handler) for kind, handler in (
        (ASSIGN_KIND, requests.on_assign_request), (REVOKE_KIND, requests.on_revoke_request)))


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _assertions(ctx)
    _public_functions(ctx)
    _tools(ctx)
    _request_handlers(ctx)
    return None


def unload(ctx):
    from kernel.tools import ToolInUseError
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
