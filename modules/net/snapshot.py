# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пер-туловая тройка снимков (арх net §7): тулы — мгновенные чтения, состояния пер-исполнения нет; восстановление —
рестарт (тело заново с теми же аргументами: тулы идемпотентны). Имена протокола носят только функции `main.py`."""

BODIES = {}


def tool_i_state(ctx, capture, tool_activity):
    return None


def tool_p_state(ctx, capture, tool_activity, prev_i, prev_p_list):
    return None


def tool_restore_body(ctx, tool_activity, i_state, p_states, load_params):
    body = BODIES[tool_activity.tool_name]
    arguments = {name: value for name, value in tool_activity.arguments}

    async def restart():
        return await body(**arguments)
    return restart
