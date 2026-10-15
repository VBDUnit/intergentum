# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль с поломками на границах: публичные функции, unload и функции состояния падают по флагам из `state`."""


def init(ctx):
    from modules.faulty import state
    from modules.faulty.public.api import boom_caught, boom_free
    from kernel.modules import FUNCTION_ATOMIC
    state.CTX = ctx
    ctx.kernel_register_public_function_atomic("boom_caught", boom_caught, "падает, ошибки ловит ядро", FUNCTION_ATOMIC,
                                               catch_errors=True)
    ctx.kernel_register_public_function_atomic("boom_free", boom_free, "падает, ошибки летят вызывающему",
                                               FUNCTION_ATOMIC)
    return None


def unload(ctx):
    from modules.faulty import state
    if state.UNLOAD_RAISES:
        raise RuntimeError("unload модуля faulty упал")
    return None


def get_i_state(ctx, capture, tool_activities):
    from modules.faulty import state
    if state.STATE_RAISES:
        raise RuntimeError("get_i_state модуля faulty упал")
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
