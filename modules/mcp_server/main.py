# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сервер MCP поверх ленты инструментальной активности."""

from kernel.modules import FUNCTION_ATOMIC

from modules.mcp_server import config, state
from modules.mcp_server.handlers import events
from modules.mcp_server.public import stdio
from modules.mcp_server.tools import server


def init(ctx):
    state.CTX = ctx
    state.SETTINGS = ctx.kernel_get_module_settings_atomic(config.Settings)
    state.OVERRIDE = None
    state.STDIO_READY.clear()
    state.PAUSE_GENERATION.set(0)
    state.SNAPSHOT_GENERATION.set(0)
    state.RESTORE_STDIO.set(None)
    for descriptor in stdio.FUNCTIONS:
        ctx.kernel_register_public_function_atomic(*descriptor)
    ctx.kernel_register_tool_atomic(**server.DESCRIPTOR)
    state.SUBSCRIPTIONS = events.subscriptions(ctx)


def unload(ctx):
    for subscription in reversed(state.SUBSCRIPTIONS):
        ctx.kernel_unsubscribe_atomic(subscription)
    if state.OVERRIDE is not None and config.has_door(
            'bootstrap', 'restore_stdio_integration', FUNCTION_ATOMIC, '(number)'):
        ctx.kernel_call_module_function_atomic('bootstrap', 'restore_stdio_integration', state.OVERRIDE)
    ctx.kernel_delete_tool_atomic(config.NAME)
    for name, *_rest in reversed(stdio.FUNCTIONS):
        ctx.kernel_unregister_public_function_atomic(name)
    state.SERVERS.clear()
    state.PACKETS.clear()
    state.CTX = None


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
    return server.resume(dict(tool_activity.arguments))
