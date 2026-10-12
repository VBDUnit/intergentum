# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль создаёт контекст захвата в `init` и не освобождает его: при выгрузке ядро снимает его по журналу контекста."""


def init(ctx):
    from kernel.snapshots import CaptureSettings
    from modules.snap_creator import state
    state.CONTEXT = ctx.kernel_create_capture_context_atomic(CaptureSettings())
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
