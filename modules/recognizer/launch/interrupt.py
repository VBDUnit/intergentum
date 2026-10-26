# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прерывание тула чужим сообщением под слотом (канон v26.100, решение архитектора 26.10; арх модуля справочный блок
§5 п.6, §15, §16).

У тула в мете `interrupt_on_newer_message=true` → при запуске в состояние модуля ложится запись «вызвавшая активность
→ слот → инструментальная активность». На добавление сообщения в ленту вызвавшей: сообщение ниже слота, автор — не
вызвавшая, не сообщение-ответ (`answer=true`: слоты соседних вызовов и заполненные отказы) → запись вычёркивается,
задачей модуля (не под замком: порядок не важен) в ленту инструментальной активности ложится `/interrupt` с метой
`recognizer.interrupt=true` и `recognizer.scanned=true`. Как тело прерывается — его дело. Запись вычёркивается и при
удалении инструментальной активности; после вливания снимка пересобирается из живых инструментальных активностей.

Синхронная часть — только чтения под замком и правка словаря записей; актов и ожиданий нет."""
from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.activity import ToolActivity
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.entities.predicates import MessagePredicate, SearchOptions
from modules.recognizer import state
from modules.recognizer.launch.common import (ANSWER_KEY, INTERRUPT_COMMAND, INTERRUPT_KEY, INTERRUPT_ON_NEWER_KEY,
                                             SCANNED_KEY)

TASK = 'recognizer.interrupt'
REBUILD_TASK = 'recognizer.interrupt_rebuild'
OWN_FEED_FROM_START = SearchOptions(stop_at_start=True, backwards=False)


def wants(ctx, tool_name):
    """Просит ли тул прерывания: мета тула (не инструментальной активности)."""
    found = ctx.kernel_find_tool_atomic(tool_name, False) if isinstance(tool_name, str) else None
    return found is not None and dict(found[0].meta).get(INTERRUPT_ON_NEWER_KEY) is True


def watch(caller_id, slot_id, tool_id):
    state.INTERRUPTS.update_or_remove(caller_id, lambda found, records: (True, (records or ()) + ((slot_id, tool_id),)))


def on_added(ctx, activity_id, message):
    """Синхронно, на каждое добавление: O(1), если у ленты нет записей."""
    found, records = state.INTERRUPTS.try_get(activity_id)
    if not found or message.author == activity_id or message.meta.find_visible(ANSWER_KEY)[0]:
        return
    verdicts = tuple((record, _below(ctx, activity_id, record[0], message.id)) for record in records)
    gone = tuple(record for record, below in verdicts if below is not False)   # сработавшие и мёртвые
    if not gone:
        return
    state.INTERRUPTS.update_or_remove(activity_id, lambda found, current: without(current, gone))
    for (_slot_id, tool_id), below in verdicts:
        if below is True:
            ctx.kernel_spawn_task_non_atomic(_interrupt_async, ctx, tool_id, name=TASK)


def without(records, gone):
    rest = tuple(record for record in (records or ()) if record not in gone)
    return bool(rest), rest


def _below(ctx, activity_id, slot_id, message_id):
    """Лежит ли сообщение ниже слота: `True` / `False`; слота в ленте нет — `None` (запись мертва — вычеркнуть).
    Проход с конца: новое сообщение обычно последнее, слот рядом."""
    seen = False
    for index in range(ctx.kernel_get_feed_length_atomic(activity_id) - 1, -1, -1):
        current = ctx.kernel_get_message_at_atomic(activity_id, index)
        if current.id == slot_id:
            return seen
        if current.id == message_id:
            seen = True
    return None


async def _interrupt_async(ctx, tool_id):
    message = Message((TextChunk(INTERRUPT_COMMAND),))
    message.meta.set(AREA_SEMILOCAL, INTERRUPT_KEY, True)
    message.meta.set(AREA_SEMILOCAL, SCANNED_KEY, True)
    try:
        ctx.kernel_add_message_atomic(tool_id, message)
    except ActivityNotFoundError:
        pass                                             # тул уже завершился — прерывать некого


async def rebuild_async(ctx):
    ids = state.INTERRUPT_RESTORED.keys_snapshot()
    for tool_id in ids:
        state.INTERRUPT_RESTORED.try_remove(tool_id)
    rebuild(ctx, ids)


def rebuild(ctx, tool_ids):
    """Живые инструментальные активности тулов с ключом → их незаполненный слот в ленте вызвавшей."""
    for tool_id in tool_ids:
        activity = ctx.kernel_find_activity_atomic(tool_id)
        if not isinstance(activity, ToolActivity) or not wants(ctx, activity.tool_name):
            continue
        caller_id = activity.emitter_id
        hit = ctx.kernel_find_message_ascending_atomic(caller_id, MessagePredicate(author=tool_id), OWN_FEED_FROM_START)
        if hit is None:
            continue
        slot = hit[1]
        if slot.meta.find_visible(ANSWER_KEY)[0] and slot.chunk_count_non_atomic() == 0:
            watch(caller_id, slot.id, tool_id)
