# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление тулов после загрузки снимка (арх §7). Чтение, рисование, графики и коды — РЕСТАРТ: тело заново с
теми же аргументами, мир они не меняют. Создание, правка и перевод документа — ОБРЫВ: повтор создал или изменил бы
файл второй раз; тело обрыва пишет, что работа прервана. Имена протокола носит только `main.py`."""
from modules.documents import state, texts
from modules.documents.tools import create, draw, find, read, render

GROUPS = (read, find, create, render, draw)
ABORT = frozenset(('create_document', 'create_document_gost', 'convert_document', 'edit_document', 'add_office_chart',
                   'add_office_shape', 'merge_pdf', 'split_pdf'))


def _bodies():
    return {descriptor['name']: body for group in GROUPS for descriptor, body in group.tools(state.SETTINGS)}


def restore_body(tool_activity):
    if tool_activity.tool_name in ABORT:
        async def abort():
            return texts.text('aborted')
        return abort
    body = _bodies()[tool_activity.tool_name]
    arguments = {name: value for name, value in tool_activity.arguments}

    async def restart():
        return await body(**arguments)
    return restart
