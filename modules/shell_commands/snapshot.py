# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление тула после загрузки снимка (арх §7): `run_shell_command_full` и `run_process` — ОБРЫВ. Команда
(программа) могла сделать что угодно необратимое, узнать точку остановки неоткуда, и повтор либо продублирует сделанное, либо наложится на
половину. Тело обрыва кладёт в ленту сообщение, что выполнение прервано и что сделано — неизвестно. Имена протокола
носит только `main.py`, здесь — исполнитель."""
from modules.shell_commands import texts


def restore_body(tool_activity):
    async def abort():
        return texts.variant('aborted')
    return abort
