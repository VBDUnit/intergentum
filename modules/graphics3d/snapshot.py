# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление тулов после загрузки снимка (арх §7.0): у всех — РЕСТАРТ, тело заново с теми же аргументами. Тул
читает свою входную версию сцены и отдаёт новую — повтор даёт ту же версию, побочных действий в мире нет. Имена
протокола носит только `main.py`."""
from modules.graphics3d import state
from modules.graphics3d.tools import cad, files, mesh, objects, scene, view

#: Группы тулов (модули с `tools(settings) → [(дескриптор, тело)]`); тулы приходят заходами (ТЗ модуля §1).
TOOL_GROUPS = (scene, objects, mesh, cad, view, files)


def bodies():
    return {descriptor['name']: body for group in TOOL_GROUPS for descriptor, body in group.tools(state.SETTINGS)}


def restart_body(tool_activity):
    """Тело воскрешения: тот же тул с аргументами из записи активности (секретных аргументов у модуля нет)."""
    body = bodies()[tool_activity.tool_name]
    arguments = {name: value for name, value in tool_activity.arguments}

    async def restart():
        return await body(**arguments)
    return restart
