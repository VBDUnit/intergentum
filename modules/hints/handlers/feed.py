# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Синхронные обработчики поводов (арх §16; ТЗ фазы 3 §2.1) — внутри чужой атомарной операции, под замком ядра.

Повод — сообщение агенту не от него самого. События:
- добавление (`MESSAGE_ADDED_EVENTS`) — обе ветки «заменить или добавить» пересылки: эмиттер жив — заполнение слота
  (нагрузка изменения сообщения), умер — добавление ближайшему живому предку (навык modules, ямы §0е);
- вставка под сообщение (`after_kernel_insert_message_after_atomic`) — отказ или вопрос распознавателя под вызовом.

На замену куска ленты (вливание сжатия) не подписаны: сводка встаёт посреди ленты (ТЗ §2.1).

Повод засчитывается: лента агента; автор — не он; агент не в скоупе `inference.disable` (служебная вставка чужого
модуля или заглушённый агент — не реплика); после сообщения в ленте только служебные (`no_forward`); не идёт снос.
Пачка — один повод: по последнему сообщению агента в пачке."""
from kernel.action_context import FRAME_ATOMIC_OPERATION
from kernel.activities import FEED_INSERTED, MessageChangePayload, added_messages, feed_changes
from kernel.entities.meta import AREA_GLOBAL
from modules.hints import declarations as decl
from modules.hints import prose, state
from modules.hints.handlers import birth

ANSWER_KEY = 'answer'
#: Операции сноса комнаты в стеке контекста: ленты поддерева обречены — поводов нет.
TEARDOWN_OPERATIONS = frozenset(('activities.delete_room', 'activities.delete_room_if_exists'))


def _in_teardown(ctx):
    return any(frame.kind == FRAME_ATOMIC_OPERATION and frame.entity in TEARDOWN_OPERATIONS
               for frame in ctx.kernel_get_action_context_atomic())


def _is_last(ctx, agent_id, message):
    """Повод — последнее сообщение ленты, ниже — только служебные."""
    index = ctx.kernel_get_feed_length_atomic(agent_id) - 1
    while index >= 0:
        current = ctx.kernel_get_message_at_atomic(agent_id, index)
        if current.id == message.id:
            return True
        if not decl.is_service(current):
            return False
        index -= 1
    return False


def consider(ctx, agent_id, message):
    """Один повод: проверки → взведённые декларации → вставка."""
    activity = decl.is_agent(ctx, agent_id)
    if activity is None or message.author == agent_id or decl.is_service(message):
        return
    if activity.meta.is_in_scope(AREA_GLOBAL, decl.INFERENCE_DISABLE_KEY):
        return
    birth.print_on_first_occasion(ctx, activity)
    if not _is_last(ctx, agent_id, message):
        return
    found = decl.collect(ctx, agent_id) + decl.stock(ctx, activity)
    if not found:
        return
    items = decl.due(ctx, agent_id, found, message)
    if items:
        decl.insert(ctx, activity, message, items)


def on_message_added(payload):
    ctx = state.CTX
    if ctx is None or _in_teardown(ctx):
        return None
    if isinstance(payload, MessageChangePayload):        # ветка замены «заменить или добавить» — заполнение слота
        message = payload.message
        if message is not None and decl.meta_value(message, ANSWER_KEY) is True and message.chunk_count_non_atomic():
            consider(ctx, payload.activity_id, message)
        return None
    last = {}
    for activity_id, message in added_messages(payload):
        last[activity_id] = message
    for activity_id, message in last.items():
        consider(ctx, activity_id, message)
    return None


def on_message_inserted(payload):
    ctx = state.CTX
    if ctx is None or _in_teardown(ctx):
        return None
    for activity_id, change in feed_changes(payload):
        if change.kind == FEED_INSERTED and change.message is not None:
            consider(ctx, activity_id, change.message)
    return None


def on_room_created(payload):
    """Проход области «все внутри» сквозь стенку комнаты (арх §16): копии таких деклараций создателя — в корневую
    активность новой комнаты. Влитая из снимка комната (`restored`) — мимо: декларации уже в её ленте."""
    ctx = state.CTX
    if ctx is None or payload.restored or payload.emitter_id is None or payload.root_activity_id is None:
        return None
    creator = ctx.kernel_find_activity_atomic(payload.emitter_id)
    root = ctx.kernel_find_activity_atomic(payload.root_activity_id)
    if creator is None or root is None:
        return None
    copies = [item for item in decl.collect(ctx, creator.id) if item.parsed.scope == prose.SCOPE_INSIDE]
    if not copies:
        return None
    with decl.service_scope(root):
        for item in copies:
            by = decl.meta_value(item.message, decl.BY_KEY)
            message = decl.declaration_message(decl.text_of(item.message))
            if by is not None:
                message.meta.set(AREA_GLOBAL, decl.BY_KEY, by)
            ctx.kernel_add_message_atomic(root.id, message)
    return None
