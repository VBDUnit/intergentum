# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление тула после загрузки снимка (арх §4: пер-туловая тройка — None, тул честно перезапускается): РЕСТАРТ —
тело заново с теми же аргументами (поиск мира не меняет, повтор безопасен; секретных аргументов нет). Имена протокола
носит только `main.py`."""
from modules.search import state


def restart_body(tool_activity):
    """Тело воскрешения: тот же тул с аргументами из записи активности (чанки вложений — по ссылке)."""
    from modules.search import tools
    bodies = {descriptor['name']: body for descriptor, body in tools.all_tools(state.SETTINGS)}
    body = bodies[tool_activity.tool_name]
    arguments = {name: value for name, value in tool_activity.arguments}

    async def restart():
        return await body(**arguments)
    return restart
