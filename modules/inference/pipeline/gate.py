# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейт синхронных обработчиков (арх §6.1; ТЗ 2.2 §2.4) — только решение, работа задачей. По порядку: снос в стеке
(лента обречена) → агентная ли активность → `inference.disable` → незаполненный слот в ленте (лента до него уже
отсылалась; канон 110 §1–§3) → замок: занят — перепроверка, свободен — задача генерации. «Своё» и «чужой стрим»
отсекают обработчики до гейта (автор сообщения — сам агент; `inference.token_receiving`). Пауза мира — задачи не
ставим: агент откладывается до снятия (арх §8б)."""
from kernel.action_context import FRAME_ATOMIC_OPERATION
from kernel.entities.activity import AgentActivity
from kernel.entities.meta import AREA_GLOBAL
from kernel.entities.predicates import COND_EQUALS, KIND_EMPTY, MessagePredicate, SearchOptions
from modules.inference import state

DISABLE_KEY = 'inference.disable'
#: Операции сноса комнаты в стеке контекста: ленты поддерева обречены — задач на них не ставим (арх §6.4.1).
TEARDOWN_OPERATIONS = frozenset(('activities.delete_room', 'activities.delete_room_if_exists'))
SLOT = MessagePredicate(kind=KIND_EMPTY, meta_key='answer', meta_condition=COND_EQUALS, meta_value=True)
OWN_FEED = SearchOptions(stop_at_start=True)


def in_teardown(ctx):
    return any(frame.kind == FRAME_ATOMIC_OPERATION and frame.entity in TEARDOWN_OPERATIONS
               for frame in ctx.kernel_get_action_context_atomic())


def wants_generation(ctx, activity_id):
    """Нужна ли генерация ленте агента сейчас (без замка): модуль не выгружается, агент жив, не выключен, незаполненного
    слота нет."""
    if state.CLOSING.get():
        return False
    activity = ctx.kernel_find_activity_atomic(activity_id)
    if not isinstance(activity, AgentActivity):
        return False
    if activity.meta.is_in_scope(AREA_GLOBAL, DISABLE_KEY):
        return False
    return ctx.kernel_find_message_ascending_atomic(activity_id, SLOT, OWN_FEED) is None


def consider(ctx, activity_id):
    if in_teardown(ctx) or not wants_generation(ctx, activity_id):
        return
    if ctx.kernel_is_world_paused_atomic():
        park(ctx, activity_id)
        return
    found, _previous = state.LOCKS.update_or_remove(
        activity_id, lambda present, value: (True, state.RECHECK) if present else (True, state.BUSY))
    if found:
        return                                    # идёт генерация: она переоценит ленту по своему концу
    from modules.inference.pipeline import generation
    from modules.inference.pipeline.stop import Control
    token = Control()
    handle = ctx.kernel_spawn_task_non_atomic(generation.run, ctx, activity_id, token,
                                              name=f'inference.generation {activity_id.value}')
    state.TASKS.set(activity_id, (token, handle))


def park(ctx, activity_id):
    """Пауза мира (арх §8б): генерации не ставим — агент ждёт снятия; ждун снятия один на модуль."""
    state.PAUSED.set(activity_id, True)
    if state.RESUME_WAITER.exchange(1) == 0:
        ctx.kernel_spawn_task_non_atomic(_resume_waiter, ctx, name='inference.resume_waiter')


async def _resume_waiter(ctx):
    """Снятие паузы — переоценка отложенных агентов по актуальной ленте. Флаг снимается до разбора: агент, отложенный
    после разбора, поднимет нового ждуна, а тот при снятой паузе вернётся сразу."""
    await ctx.kernel_wait_world_resumed_async()
    state.RESUME_WAITER.set(0)
    for activity_id in state.PAUSED.keys_snapshot():
        state.PAUSED.try_remove(activity_id)
        consider(ctx, activity_id)
