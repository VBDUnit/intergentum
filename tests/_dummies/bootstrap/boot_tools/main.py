# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фикстура стенда бутстрапа: только тулы-корни; канала не захватывает (это дело бутстрапа)."""


def init(ctx):
    from modules.boot_tools import state, tools
    state.CTX = ctx
    tools.register_tools(ctx)
    tools.register_global_tools(ctx)
    return None


def unload(ctx):
    return None


def get_i_state(ctx, tool_activities):
    return None


def get_p_state(ctx, tool_activities, prev_i, prev_p_list):
    return None


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, tool_activity):
    return None


def get_tool_p_state(ctx, tool_activity, prev_i, prev_p_list):
    return None


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
