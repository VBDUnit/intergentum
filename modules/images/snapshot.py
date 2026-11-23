# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление тулов после загрузки снимка (арх §7): у всех — РЕСТАРТ, тело заново с теми же аргументами. Тулы
порождают новые чанки из входа и мир не меняют — повтор безопасен. Имена протокола носит только `main.py`."""
from modules.images import state
from modules.images.tools import animation, draw, info, overlay, render, scopes, tone, transform


def _bodies():
    return {descriptor['name']: body for group in (info, transform, tone, scopes, draw, overlay, animation, render)
            for descriptor, body in group.tools(state.SETTINGS)}


def restart_body(tool_activity):
    """Тело воскрешения: тот же тул с аргументами из записи активности (секретных аргументов у модуля нет)."""
    body = _bodies()[tool_activity.tool_name]
    arguments = {name: value for name, value in tool_activity.arguments}

    async def restart():
        return await body(**arguments)
    return restart
