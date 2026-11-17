# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление функции-проверки (ТЗ 2.3 §2.13; арх модуля §16): функция-проверка не переживает снимок, ядро при
загрузке выпускает синхронное событие о восстановлении активности, запущенной с проверкой, — распознаватель подменой
нагрузки отдаёт проверку заново, если в первом сообщении активности лежит его документ. Здесь — только поиск строки
под замком; сам документ и права читаются, когда ядро позовёт проверку (вне замка). Чужая активность — не отвечать:
ядро оборвёт её с текстом.

Цепочка событий: обработчик ничего не меняет (только читает первое сообщение) — колец нет."""
from kernel.events import HandlerResult
from kernel.entities.activity import PAYLOAD_ARGUMENT, ToolLaunchParams
from kernel.tools import is_secret_placeholder
from modules.recognizer import state, texts
from modules.recognizer.launch import check


def on_tool_restoring(payload):
    ctx = state.CTX
    if _lost_secret(ctx, payload.tool_name, payload.arguments):
        return HandlerResult.substitute(body=secret_lost, launch_check=allow_abort)
    if payload.activity_id is None or not check.is_mine(ctx, payload.activity_id):
        return None
    return HandlerResult.substitute(launch_check=check.restored(ctx, payload.activity_id, payload.tool_name,
                                                                payload.arguments))


async def secret_lost():
    """Секрет отсутствует в записи намеренно: исходное тело с заглушкой не исполняется."""
    return texts.text('restore.secret')


async def allow_abort():
    """Тело обрыва не выполняет исходное действие и не требует повторной проверки его аргументов."""
    return True


def _lost_secret(ctx, tool_name, arguments):
    """Секрет может принадлежать самому тулу или его разобранной нагрузке."""
    found = ctx.kernel_find_tool_atomic(tool_name, False)
    pairs = dict(arguments)
    if found is not None and any(argument.secret and argument.name in pairs
                                 and is_secret_placeholder(pairs[argument.name]) for argument in found[0].arguments):
        return True
    payload = pairs.get(PAYLOAD_ARGUMENT)
    return isinstance(payload, ToolLaunchParams) and _lost_secret(ctx, payload.tool_name, payload.arguments)
