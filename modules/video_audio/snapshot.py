# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление тулов после загрузки снимка (арх §4, §7): у всех — РЕСТАРТ, тело заново с теми же аргументами. Тулы
читают вход и кладут новый чанк, мир сверх результата не меняют — повтор безопасен. Имена протокола носит только
`main.py`."""
from modules.video_audio import state


def _bodies():
    from modules.video_audio import tools
    return {descriptor['name']: body for descriptor, body in tools.all_tools(state.SETTINGS)}


def restart_body(tool_activity):
    """Тело воскрешения: тот же тул с аргументами из записи активности (секретных аргументов у модуля нет)."""
    body = _bodies()[tool_activity.tool_name]
    arguments = {name: value for name, value in tool_activity.arguments}

    async def restart():
        return await body(**arguments)
    return restart
