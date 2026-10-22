# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тело для влитой из снимка инструментальной активности модуля (арх §7, пер-туловая тройка).

`run_python_full` — ОБРЫВ: скрипт на настоящем Python мог сделать что угодно необратимое — записать файл,
отправить запрос, запустить процесс; узнать точку остановки неоткуда, и повтор либо продублирует сделанное, либо
наложится на половину."""
from modules.python_scripts import texts


def restore_body(tool_activity):
    async def aborted():
        return texts.variant('aborted')
    return aborted
