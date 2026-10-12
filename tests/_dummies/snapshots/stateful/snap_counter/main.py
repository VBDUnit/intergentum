# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль со состоянием: счётчик в I, диф счётчика в P (чистая функция — память дифа приходит аргументами),
пер-туловая пара у тула `snap_hold`. Журнал вызовов — в `state`."""


def init(ctx):
    from modules.snap_counter import state
    from modules.snap_counter.tools.hold import DESCRIPTION, body
    state.CTX = ctx
    state.reset()
    ctx.kernel_register_tool_atomic('snap_hold', body, DESCRIPTION, (), default_timeout=0)
    return None


def unload(ctx):
    return None


def get_i_state(ctx, capture, tool_activities):
    from kernel.atomic import current_operation_name, in_atomic_operation
    from modules.snap_counter import state
    ids = tuple(activity.id for activity in tool_activities())
    state.I_CALLS.append((in_atomic_operation(), current_operation_name(), ids, capture))
    return {'count': state.COUNT, 'tools': len(ids)}


def get_p_state(ctx, capture, tool_activities, prev_i, prev_p_list):
    from modules.snap_counter import state
    last = prev_p_list[-1] if prev_p_list else prev_i
    result = None if last is not None and last.get('count') == state.COUNT else {'count': state.COUNT}
    state.P_CALLS.append((prev_i, tuple(prev_p_list), result, capture))
    return result


def restore_state(ctx, i_state, p_state_list, load_params):
    return None


def get_tool_i_state(ctx, capture, tool_activity):
    from modules.snap_counter import state
    state.TOOL_I_CALLS.append(tool_activity.id)
    state.TOOL_CAPTURES.append(capture)
    return {'tool': tool_activity.tool_name}


def get_tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    from modules.snap_counter import state
    state.TOOL_P_CALLS.append(tool_activity.id)
    state.TOOL_CAPTURES.append(capture)
    return state.TOOL_P_VALUE


def restore_tool_state(ctx, tool_activity, i_state, p_states, load_params):
    return None
