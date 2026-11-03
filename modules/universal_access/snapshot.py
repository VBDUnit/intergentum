# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление тула после загрузки снимка (арх §4: пер-туловая тройка — None): РЕСТАРТ — тело заново с теми же
аргументами. Права и вызовы прошлой жизни остаются в ленте: права — ровно на те же значения (та же пачка), по «И» они
не мешают новым; дочерние активности прошлой жизни — самостоятельные носители, их судьба штатная. Секретных
аргументов нет. Имена протокола носит только `main.py`."""
from modules.universal_access import state


def restart_body(tool_activity):
    """Тело воскрешения: тот же тул с аргументами из записи активности."""
    from modules.universal_access import tools
    bodies = {descriptor['name']: body for descriptor, body in tools.all_tools(state.SETTINGS)}
    body = bodies[tool_activity.tool_name]
    arguments = {name: value for name, value in tool_activity.arguments}

    async def restart():
        return await body(**arguments)
    return restart
