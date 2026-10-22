# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Восстановление функции-проверки (ТЗ 2.3 §2.13; арх модуля §16): функция-проверка не переживает снимок, ядро при
загрузке выпускает синхронное событие о восстановлении активности, запущенной с проверкой, — распознаватель подменой
нагрузки отдаёт проверку заново, если в первом сообщении активности лежит его документ. Здесь — только поиск строки
под замком; сам документ и права читаются, когда ядро позовёт проверку (вне замка). Чужая активность — не отвечать:
ядро оборвёт её с текстом.

Цепочка событий: обработчик ничего не меняет (только читает первое сообщение) — колец нет."""
from kernel.events import HandlerResult
from modules.recognizer import state
from modules.recognizer.launch import check


def on_tool_restoring(payload):
    ctx = state.CTX
    if payload.activity_id is None or not check.is_mine(ctx, payload.activity_id):
        return None
    return HandlerResult.substitute(launch_check=check.restored(ctx, payload.activity_id, payload.tool_name,
                                                                payload.arguments))
