# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Две постоянные синхронные подписки ожидания (В3(б)): смерть активности — цель из индекса → снимок последнего
непустого сообщения в ячейку каждого ждущего и побудка; добавление сообщения — своя лента ждущего из индекса →
сообщение с метой `operator` владельца-модуля и текстом `/cancel` → ячейка отмены и побудка; сигнал модуля
распознавания `/interrupt` (канон v26.100) → флаг прерывания и побудка. Не в индексе — `None`
за одну выборку из словаря: стоимость O(1) на событие. Только чтения под замком, ни одного акта."""
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.entities.predicates import KIND_NON_EMPTY, MessagePredicate, SearchOptions
from modules.basic_tools import state
from modules.basic_tools.common import MODULE, OPERATOR_KEY, is_interrupt, message_text
from modules.basic_tools.tools.deliver import CANCEL_WORD
from modules.basic_tools.tools.wait import EMPTY

LAST_NON_EMPTY = MessagePredicate(kind=KIND_NON_EMPTY)
OWN_FEED_SNAPSHOT = SearchOptions(stop_at_start=True, snapshot=True)


def on_activity_deleting(payload):
    found, waitings = state.WAITS.try_get(payload.activity_id)
    if not found:
        return None
    hit = state.CTX.kernel_find_message_ascending_atomic(payload.activity_id, LAST_NON_EMPTY, OWN_FEED_SNAPSHOT)
    snapshot = hit[1] if hit is not None else EMPTY
    for waiting in waitings:
        waiting.death = snapshot
        waiting.wake()
    return None


def _is_operator_cancel(message):
    for key, value in message.meta.pairs():
        if key.name == OPERATOR_KEY and key.area == AREA_SEMILOCAL and key.owner == MODULE and value is True:
            break
    else:
        return None
    text = message_text(message).strip()
    if text != CANCEL_WORD and not text.startswith(CANCEL_WORD + ' '):
        return None
    return text[len(CANCEL_WORD):].strip()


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
        found, waiting = state.WAITERS.try_get(activity_id)
        if not found:
            continue
        if is_interrupt(message):
            waiting.interrupted = True               # под слотом ответа — чужое сообщение (канон v26.100)
            waiting.wake()
            continue
        reason = _is_operator_cancel(message)
        if reason is None:
            continue
        waiting.cancel = reason
        waiting.wake()
    return None
