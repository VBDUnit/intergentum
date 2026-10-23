# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Подставной модуль `net` стенда модуля gui: серверные акты `net.http_server.*` и `net.local.addresses` по канону
`net` §10 поверх «провода» в памяти (`wire`) — тест играет браузер. Настоящий поставщик транспорта
(арх `architecture_module_net.md`) пишется отдельно; когда он появится, стенд возьмёт его в медленном слое.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
_ACTS = []


def init(ctx):
    from modules.net import acts, wire
    wire.reset()
    _ACTS.clear()
    for name, body, categories, arguments, sync, description in acts.ACTS:
        ctx.kernel_register_act_atomic(name, body, categories, arguments, sync, description)
        _ACTS.append(name)
    return None


def unload(ctx):
    from modules.net import wire
    for name in reversed(_ACTS):
        ctx.kernel_delete_act_atomic(name)
    _ACTS.clear()
    wire.reset()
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
    return None
