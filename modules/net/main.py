# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль сетевых протоколов — `net` (арх `architecture_module_net.md`; ТЗ модуля net).

Поставщик «общественных» сетевых актов системы: HTTP-сервер и клиент, TCP, веб-сокеты, адреса машины; тулы
диагностики. Протокол — либа `httpwire` (оригинал здесь, `lib/httpwire/`); тела актов — обвязка сокетов. `init`:
состояние → настройки → акты → публичные функции → тулы → подписки последними. Состояния модуля в кадре снимка нет: слушатели и
соединения — свойства живого процесса, невосстановимы (арх §4); потребители переподнимают своё сами.
"""
from modules.net import schema, snapshot, state

TOOL_FINISHED = 'tool_activity_finished_atomic'
TOOL_FINISHED_AFTER_DELETE = 'tool_body_finished_after_delete_atomic'
MODULE_UNLOADED = 'module_unloaded_atomic'
SETTINGS_CHANGED = 'module_settings_changed_atomic'


def _settings(ctx):
    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.NetSettings))


def _public_functions(ctx):
    from modules.net.public import api
    for name, function, function_class, description in api.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(name, function, description, function_class)
    state.FUNCTIONS = tuple(name for name, _function, _class, _description in api.FUNCTIONS)


def _acts(ctx):
    from modules.net import acts
    names = []
    for passport in acts.ACTS:
        ctx.kernel_register_act_atomic(passport['name'], passport['body'], passport['categories'],
                                       passport['arguments'], acts.SYNC_CLASS, passport['description'],
                                       kind=passport['kind'], visibility=passport['visibility'],
                                       wrapper=passport['wrapper'])
        names.append(passport['name'])
    state.ACTS = tuple(names)


def _tools(ctx):
    from modules.net.tools import diagnostics
    names = []
    for descriptor, body in diagnostics.TOOLS:
        ctx.kernel_register_tool_atomic(body=body, **descriptor)
        snapshot.BODIES[descriptor['name']] = body
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def _subscriptions(ctx):
    from kernel.events import FORM_ASYNC_TASK
    from modules.net.handlers import owners, settings
    state.SUBSCRIPTIONS = (
        ctx.kernel_subscribe_atomic(SETTINGS_CHANGED, settings.on_settings_changed, FORM_ASYNC_TASK, 0, settings.EMITS),
        ctx.kernel_subscribe_atomic(TOOL_FINISHED, owners.on_tool_finished, FORM_ASYNC_TASK, 0, owners.EMITS),
        ctx.kernel_subscribe_atomic(TOOL_FINISHED_AFTER_DELETE, owners.on_tool_finished, FORM_ASYNC_TASK, 0,
                                    owners.EMITS),
        ctx.kernel_subscribe_atomic(MODULE_UNLOADED, owners.on_module_unloaded, FORM_ASYNC_TASK, 0, owners.EMITS),
    )


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _acts(ctx)
    _public_functions(ctx)
    _tools(ctx)
    _subscriptions(ctx)
    return None


async def prepare_unload_async(ctx):
    """Подготовка к выгрузке (арх 060): акты модуля ещё живы — все слушатели и соединения закрываются (навык `acts`
    §3: завершающие асинхронные акты при выгрузке — здесь, `unload` синхронна)."""
    from modules.net.acts import RELEASE_ACT
    from modules.net.acts.resources import OWNER_ALL
    await ctx.kernel_get_act_atomic(RELEASE_ACT).run_async(OWNER_ALL, '')
    return None


def unload(ctx):
    from kernel.tools import ToolInUseError
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    for name in reversed(state.TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass        # живое исполнение держит имя до своего конца — остаток снимет ядро по журналу
    snapshot.BODIES.clear()
    for name in reversed(state.FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
    for name in reversed(state.ACTS):
        ctx.kernel_delete_act_atomic(name)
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
