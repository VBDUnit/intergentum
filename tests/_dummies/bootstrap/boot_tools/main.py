# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фикстура стенда бутстрапа: только тулы-корни; канала не захватывает (это дело бутстрапа)."""


def init(ctx):
    from modules.boot_tools import state, tools
    state.CTX = ctx
    tools.register_tools(ctx)
    tools.register_global_tools(ctx)
    return None


async def prepare_unload_async(ctx):
    """Стадия подготовки к выгрузке (арх 060): прощание — в ленту комнаты корня, пока она жива (корень-тул умирает
    вместе со своим тулом на остановке сущностей модуля, которая идёт следом за стадией)."""
    from modules.boot_tools import tools
    tools.farewell()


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
    """Воскрешение корней стенда после загрузки снимка (1.15д): эхо продолжает слушать ленту с начала — новых сообщений
    от `stdin` после снимка оно ещё не видело; остальным телам продолжения нет."""
    from modules.boot_tools import tools
    return tools.restore_body(tool_activity.tool_name)
