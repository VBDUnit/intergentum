# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление тула после загрузки снимка (арх §4, §7): `run_shell_command` — ОБРЫВ. Прогон жил в отдельном
процессе, которого после восстановления нет: продолжить нечем, повторить опасно — строка могла изменить файлы, и повтор
сделал бы это дважды. Тело обрыва кладёт в ленту сообщение, что выполнение прервано и что сделано — неизвестно. Имена
протокола носит только `main.py`, здесь — исполнитель."""
from modules.safe_shell import texts


def restore_body(tool_activity):
    async def abort():
        return texts.variant('aborted')
    return abort
