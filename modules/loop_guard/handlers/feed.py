# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчики событий лент (арх §16; ТЗ §6) — синхронные: под замком ядра только разбор и словарные операции,
лечение — задачей. Гейты по порядку, дешёвые первыми: пауза мира (на паузе модуль слеп целиком, §8б) → лента агента
→ `loop_guard.disable` у агента.

Добавление и правка — разные события об одном и том же (`pitfalls.md` §0е): поток ответа приходит дописыванием
хвостового чанка (правка), конец потока — правкой меты (`inference.token_receiving` → false), ответ тула — заполнением
слота (правка ветки «заменить или добавить»), чужое сообщение — добавлением. Учитывается всё; сообщение — один раз."""
from kernel.activities.model import MessageChangePayload, added_messages
from kernel.entities.activity import AgentActivity
from modules.loop_guard import pipeline, state

DISABLE_KEY = 'loop_guard.disable'


def _agent(ctx, activity_id):
    if activity_id is None or ctx.kernel_is_world_paused_atomic():
        return None
    activity = ctx.kernel_find_activity_atomic(activity_id)
    if not isinstance(activity, AgentActivity):
        return None
    found, disabled = activity.meta.find_visible(DISABLE_KEY)
    return None if found and disabled else activity


def _consider(ctx, activity, message):
    if message is None:
        return
    if pipeline.receiving(message):
        if pipeline.own(message, activity.id):
            pipeline.portion(ctx, activity, message)
        return
    pipeline.finished(ctx, activity, message)


def on_message_added(payload):
    if isinstance(payload, MessageChangePayload):
        return on_message_changed(payload)              # «заменить или добавить», ветка замены — правка
    ctx = state.CTX
    for activity_id, message in added_messages(payload):
        activity = _agent(ctx, activity_id)
        if activity is not None:
            _consider(ctx, activity, message)
    return None


def on_message_changed(payload):
    if not isinstance(payload, MessageChangePayload):
        return None                                      # правка меты чанка и прочее не о сообщении ленты
    ctx = state.CTX
    activity = _agent(ctx, payload.activity_id)
    if activity is not None:
        _consider(ctx, activity, payload.message)
    return None
