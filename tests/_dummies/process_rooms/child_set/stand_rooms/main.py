# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фикстура стенда процессной комнаты (ТЗ 1.14 §3 п.4, часть А): тулы и комнатный тул стенда — у родителя и у
ребёнка одни и те же; у ребёнка дополнительно — минимальная сторона канала: захват в `init`, корневая по
`launch_params`, перекачка «лента корневой ↔ канал» проекцией ядра (`FeedProjection`, ТЗ 1.15ж, пакет 4.12), снос по
`finish` и концу потока, остановка по смерти корневой.
Это фикстура теста ядра, не двойник бутстрапа: настроек корня, `keep_alive` и автора `stdin` у неё нет."""


def init(ctx):
    from kernel.events import FORM_ASYNC_TASK
    from kernel.modules import ALL_MODULES_LOADED
    from modules.stand_rooms import flow, state
    state.CTX = ctx
    state.ROOM_ID = None
    state.ROOT_ID = None
    state.PROJECTION = state.WRITER = None
    state.SENT.clear()
    state.SHUTTING_DOWN = False
    flow.register_tools(ctx)
    state.HANDLE = ctx.kernel_try_capture_stdio_handle_atomic()
    if state.HANDLE is not None:
        ctx.kernel_subscribe_atomic(ALL_MODULES_LOADED, flow.on_all_loaded, FORM_ASYNC_TASK)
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
