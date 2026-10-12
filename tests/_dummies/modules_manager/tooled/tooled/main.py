# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул-долгожитель: проверка остановки при выгрузке и [tool_timeouts]."""


def init(ctx):
    from modules.tooled import state
    from modules.tooled.tools.sleeper import DESCRIPTION, body, stubborn_body
    state.CTX = ctx
    ctx.kernel_register_tool_atomic("sleeper", body, DESCRIPTION, (), default_timeout=0)
    ctx.kernel_register_tool_atomic("stubborn", stubborn_body, DESCRIPTION, (), default_timeout=0)
    return None


def unload(ctx):
    from modules.tooled import state
    state.UNLOADED = True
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
