# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Побудка ждущих тел `ask_user` (`tools/ask_user.py`): синхронный обработчик «сообщение добавлено» — лента ждущего из
словаря ждунов и автор не он сам → побудка. Не ждун — одна выборка из словаря; только чтения под замком, ни одного
акта. Ответ тело ищет само по своей ленте: обработчик лишь будит."""
from modules.gui import state


def _added(payload):
    """Пары `(лента, сообщение)` нагрузки одиночного или пачечного добавления."""
    items = getattr(payload, 'items', None)
    if items:
        return tuple(items)
    message = getattr(payload, 'message', None)
    if message is None:
        return ()
    return ((payload.activity_id, message),)


def on_message_added(payload):
    for activity_id, message in _added(payload):
        found, waiter = state.ASK_WAITERS.try_get(activity_id)
        if found and message.author != activity_id:
            waiter.wake()
    return None
