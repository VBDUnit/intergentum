# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчики лент (арх §6.1, §16; ТЗ 2.2 §2.3) — синхронные, только решение: задачу генерации ставит гейт.

Цепочка событий (навык event-handlers §7): решение → задача (кадр `task` рвёт стек) → задача пишет ответ в ленту
агента → события добавления и правки той же ленты → эти же обработчики → автор — сам агент → выход первой строкой.
Кольцо затухает на первом шаге; `emits=()` у всех подписок.

Добавление: сообщение собеседника (не сам агент, не идущий чужой стрим) → гейт. Правка: заполнился ответ тула (`answer`,
≥ 1 чанк, автор — инструментальная активность) → сначала `finish_task` (агент завершён — генерации нет), иначе гейт;
правки сообщений самого агента и чужих стримов — мимо. Повторная генерация по правке старого ответа (сжатие) отсекается
правилом хвоста: запрос, кончающийся репликой агента, не отправляется. Рождение агента со стартовыми сообщениями
(вердикт И2) — как добавление."""
from kernel.activities import FEED_EDITED, MessageChangePayload, added_messages, feed_changes
from kernel.entities.activity import AgentActivity, ToolActivity
from modules.inference import state
from modules.inference.build import view
from modules.inference.pipeline import gate
from modules.inference.pipeline.answer import TOKEN_RECEIVING_KEY
from modules.inference.tools import finish_task


def on_message_added(payload):
    if isinstance(payload, MessageChangePayload):
        return on_message_changed(payload)              # «заменить или добавить», ветка замены — правка (заполнение слота)
    for activity_id, message in added_messages(payload):
        if message.author == activity_id:
            continue
        found, receiving = message.meta.find_visible(TOKEN_RECEIVING_KEY)
        if found and receiving is True:
            continue
        gate.consider(state.CTX, activity_id)
    return None


def on_message_changed(payload):
    ctx = state.CTX
    for activity_id, change in feed_changes(payload):
        message = change.message
        if change.kind != FEED_EDITED or message is None or message.author == activity_id:
            continue
        found, answer = message.meta.find_visible(view.ANSWER_KEY)
        if not found or answer is not True or not message.chunk_count_non_atomic():
            continue
        author = ctx.kernel_find_activity_atomic(message.author) if message.author is not None else None
        if not isinstance(author, ToolActivity):
            continue
        if author.tool_name == finish_task.NAME and author.tool_owner == ctx.module_name:
            finish_task.on_filled(ctx, activity_id)
            continue
        gate.consider(ctx, activity_id)
    return None


def on_agent_created(payload):
    if payload.activity_id is None or payload.restored:
        return None
    if isinstance(state.CTX.kernel_find_activity_atomic(payload.activity_id), AgentActivity):
        gate.consider(state.CTX, payload.activity_id)
    return None
