# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль статичных графов — `graphs` (арх `architecture_module_graphs.md`; ТЗ graphs).

Графа как сущности нет: тулы модуля раздают и отзывают права на тул отправки (Grant-API модуля ролей) и кладут
агентам проекцию «Каналы связи»; узлы-программы — долгоживущие тулы. `init`: состояние → настройки → утверждения (`graphs.*` над описанием графа) → тулы →
подписки (изменения лент будят узлы). Публичных функций и актов нет.
Состояния модуля в кадре снимка нет; пер-туловая тройка — `snapshot.py` (РЕСТАРТ)."""
from modules.graphs import schema, snapshot, state


def _settings(ctx):
    state.SETTINGS = schema.check(ctx.kernel_get_module_settings_atomic(schema.GraphsSettings))


def _assertions(ctx):
    from modules.graphs.assertions import graph
    names = []
    for descriptor in graph.ASSERTIONS:
        ctx.kernel_register_assertion_atomic(**descriptor)
        names.append(descriptor['name'])
    state.ASSERTIONS = tuple(names)


def _tools(ctx):
    from modules.graphs.tools import edges, graph, node
    names = []
    for descriptor, body in edges.TOOLS + node.TOOLS + graph.TOOLS:
        ctx.kernel_register_tool_non_atomic(body=body, **descriptor)
        names.append(descriptor['name'])
    state.TOOLS = tuple(names)


def _subscriptions(ctx):
    from kernel.activities import MESSAGE_ADDED_EVENTS, MESSAGE_CHANGED_EVENTS
    from kernel.events import FORM_SYNC
    from modules.graphs.handlers import feeds
    subscriptions = []
    for event in MESSAGE_ADDED_EVENTS:
        subscriptions.append(ctx.kernel_subscribe_atomic(event, feeds.on_message_added, FORM_SYNC, 0, feeds.EMITS))
    for event in MESSAGE_CHANGED_EVENTS:
        if event not in MESSAGE_ADDED_EVENTS:
            subscriptions.append(ctx.kernel_subscribe_atomic(event, feeds.on_message_changed, FORM_SYNC, 0,
                                                             feeds.EMITS))
    state.SUBSCRIPTIONS = tuple(subscriptions)


def init(ctx):
    state.reset()
    state.CTX = ctx
    _settings(ctx)
    _assertions(ctx)
    _tools(ctx)
    _subscriptions(ctx)
    return None


def unload(ctx):
    """Тулы — в обратном порядке (тела уже сняты ядром перед `unload`); имя, занятое живой порождённой комнатой, снимет
    ядро по журналу."""
    from kernel.tools import ToolInUseError
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    for name in reversed(state.TOOLS):
        try:
            ctx.kernel_delete_tool_atomic(name)
        except ToolInUseError:
            pass
    for name in reversed(state.ASSERTIONS):
        ctx.kernel_delete_assertion_atomic(name)
    state.reset()
    return None


def get_i_state(ctx, capture, tool_activities):
    return None                     # модуль не помнит, что создавал (арх §4)


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    return None


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return snapshot.tool_restore_body(tool_activity)
