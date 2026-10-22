# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тела для влитых из снимка инструментальных активностей модуля (арх §7, пер-туловая тройка).

`run_python` — ОБРЫВ: скрипт мог совершить необратимую запись в объявленные пути, точки остановки не узнать, повтор
продублирует запись или наложится на половину прежней. `list_packages` / `describe_package` — РЕСТАРТ: чистое чтение
готового каталога."""
from modules.typhon_heavy import texts
from modules.typhon_heavy.tools import packages

RESTART_BODIES = {'list_packages': packages.list_packages, 'describe_package': packages.describe_package}


def restore_body(tool_activity):
    restart = RESTART_BODIES.get(tool_activity.tool_name)
    if restart is not None:
        arguments = dict(tool_activity.arguments)

        async def body():
            return await restart(**arguments)
        return body

    async def aborted():
        return texts.variant('aborted')
    return aborted
