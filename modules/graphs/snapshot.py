# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пер-туловая тройка снимков (арх §7): у всех тулов модуля I/P — `None` (состояние — ленты и права), контракт —
РЕСТАРТ: тело заново с теми же аргументами; сверку «уже сделано» делает само тело (идемпотентные расширение и
проекция; у узлов — отметки обработанных писем в своей ленте). Имена протокола носят только функции `main.py`."""
from modules.graphs.tools import edges, graph, node

BODIES = {}
for _descriptor, _body in edges.TOOLS + node.TOOLS + graph.TOOLS:
    BODIES[_descriptor['name']] = _body


def tool_restore_body(tool_activity):
    body = BODIES[tool_activity.tool_name]
    arguments = {name: value for name, value in tool_activity.arguments}

    async def restart():
        return await body(**arguments)
    return restart
