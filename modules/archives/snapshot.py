# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление тулов после загрузки снимка (арх §7). Просмотр, проверка, распаковка и сборка в ленту — РЕСТАРТ:
тело заново с теми же аргументами, мир они не меняют. Распаковка и сборка на диск (`dest` задан) — ОБРЫВ: повтор
записал бы файлы второй раз; тело обрыва пишет, что работа прервана. Имена протокола носит только `main.py`."""
from modules.archives import state, texts
from modules.archives.tools import create, extract, inspect

GROUPS = (inspect, extract, create)
WRITES_WITH_DEST = frozenset(('archive_extract', 'archive_create'))


def _bodies():
    return {descriptor['name']: body for group in GROUPS for descriptor, body in group.tools(state.SETTINGS)}


def restore_body(tool_activity):
    arguments = {name: value for name, value in tool_activity.arguments}
    if tool_activity.tool_name in WRITES_WITH_DEST and str(arguments.get('dest') or '').strip():
        async def abort():
            return texts.text('aborted')
        return abort
    body = _bodies()[tool_activity.tool_name]

    async def restart():
        return await body(**arguments)
    return restart
