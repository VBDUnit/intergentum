# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление тулов после загрузки снимка (арх §7): у всех двенадцати — РЕСТАРТ, тело заново с теми же
аргументами. Вычисление чисто по построению (у языка нет файлов, сети, времени, случайности) — повтор даёт тот же
результат и следов не оставляет. Имена протокола носит только `main.py`, здесь — исполнитель."""
from modules.typhon_light.tools import calculate, regex

BODIES = {calculate.NAME: calculate.calculate}
BODIES.update((descriptor['name'], body) for descriptor, body in regex.TOOLS)


def restart_body(tool_activity):
    """Тело воскрешения: тот же тул с аргументами из записи активности (секретных аргументов у модуля нет)."""
    body = BODIES[tool_activity.tool_name]
    arguments = {name: value for name, value in tool_activity.arguments}

    async def restart():
        return await body(**arguments)
    return restart
