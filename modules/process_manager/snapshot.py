# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление тулов после загрузки снимка (арх §7): перечни — РЕСТАРТ (чистое чтение факта у ОС, идемпотентно);
снятие и настройка — ОБРЫВ: процесса из вызова после перезапуска заведомо нет, повтор либо промахнётся, либо попадёт в
чужой процесс с переиспользованным номером. Имена протокола носит только `main.py`, здесь — исполнитель."""
from modules.process_manager import texts
from modules.process_manager.tools import killing, listing, tuning

RESTART = {descriptor['name']: body for descriptor, body in listing.TOOLS}
ABORT = frozenset(descriptor['name'] for descriptor, _body in killing.TOOLS + tuning.TOOLS)


def restore_body(tool_activity):
    name = tool_activity.tool_name
    if name in ABORT:
        async def abort():
            return texts.variant('aborted')
        return abort
    body = RESTART[name]
    arguments = {key: value for key, value in tool_activity.arguments}

    async def restart():
        return await body(**arguments)
    return restart
