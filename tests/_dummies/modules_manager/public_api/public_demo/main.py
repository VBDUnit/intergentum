# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции трёх классов и лжецы для гейтов."""


def init(ctx):
    from modules.public_demo import state
    from modules.public_demo.public.api import add_fast, add_slow, add_async, fast_with_act, calls_async_from_atomic
    from kernel.modules import FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC, FUNCTION_ASYNC
    state.CTX = ctx
    ctx.kernel_register_public_function_atomic("add_fast", add_fast, "сложить быстро", FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic("add_slow", add_slow, "сложить долго", FUNCTION_NON_ATOMIC)
    ctx.kernel_register_public_function_atomic("add_async", add_async, "сложить асинхронно", FUNCTION_ASYNC)
    ctx.kernel_register_public_function_atomic("fast_with_act", fast_with_act, "лжёт о классе: акт внутри", FUNCTION_ATOMIC)
    ctx.kernel_register_public_function_atomic("calls_async_from_atomic", calls_async_from_atomic, "атомарная зовёт асинхронную дверь", FUNCTION_ATOMIC)
    return None


def unload(ctx):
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
