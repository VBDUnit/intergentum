# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фикстура стенда процессной комнаты (ТЗ 1.14 §3 п.4): тулы и комнатный тул стенда — у родителя и у ребёнка одни и
те же; корневая главной комнаты (агент или тул этого модуля) отвечает на вход вместо инференса («привет…» — эхо, «стоп» — снос). Канал
вверх не захватывает и корневую не создаёт — это делает настоящий bootstrap того же набора (записка
`design_bootstrap_and_run.md` §4)."""


def init(ctx):
    from kernel.activities import MESSAGE_ADDED_EVENTS
    from kernel.events import FORM_SYNC
    from modules.stand_rooms import flow, state
    state.CTX = ctx
    flow.register_tools(ctx)
    for name in MESSAGE_ADDED_EVENTS:
        ctx.kernel_subscribe_atomic(name, flow.on_feed_added, FORM_SYNC)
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
