# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фикстура: попытка захвата канала вне init — в обработчике «все модули загружены» (ТЗ 1.14 §1 п.3)."""


def _on_loaded(payload):
    from modules.cap_late import state
    try:
        state.CTX.kernel_try_capture_stdio_handle_atomic()
    except Exception as error:                  # фикстура записывает ошибку для ассерта теста
        state.ERRORS.append(type(error).__name__)
    return None


def init(ctx):
    from modules.cap_late import state
    from kernel.events import FORM_SYNC
    from kernel.modules import ALL_MODULES_LOADED
    state.CTX = ctx
    state.ERRORS.clear()
    ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, _on_loaded, FORM_SYNC)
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
