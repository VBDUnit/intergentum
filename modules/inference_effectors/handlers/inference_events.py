# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные события инференса (арх §16): «ответ получен целиком» и «поток оборван». Обработчики мгновенные — поиск
ждущего по `activity_id` и запись исхода; чужие агенты — мимо. Подписка — по «все модули загружены» (в `init` чужие
публичные функции не зовут, навык `modules` §5 п.13), отписка — в `unload`. Наличие функций — в `init`
(арх §3)."""
from modules.inference_effectors import room, state

INFERENCE = 'inference'
EVENTS = ('after_receive_completed', 'after_receive_interrupted')
EMITS = ()


def _waiter(payload):
    agent_id = payload.get('activity_id') if isinstance(payload, dict) else None
    if agent_id is None or state.WAITERS is None:
        return None
    found, waiter = state.WAITERS.try_get(agent_id.value)
    return waiter if found else None


def on_completed(payload):
    waiter = _waiter(payload)
    if waiter is not None:
        waiter.put((room.COMPLETED, payload.get('message_id'), payload.get('output_limit_reached', False)))
    return None


def on_interrupted(payload):
    waiter = _waiter(payload)
    if waiter is not None:
        waiter.put((room.INTERRUPTED, payload.get('message_id'), payload))
    return None


HANDLERS = {'after_receive_completed': on_completed, 'after_receive_interrupted': on_interrupted}


def subscribe(ctx):
    """Подписаться на оба события (наличие функций с нужным классом проверил `init`) → пары «отписка, id»."""
    return tuple((f'unsubscribe_{event}_event_sync',
                  ctx.kernel_call_module_function_atomic(INFERENCE, f'subscribe_{event}_event_sync', HANDLERS[event]))
                 for event in EVENTS)


def unsubscribe(ctx):
    """Отписаться у инференса; он уже выгружен — отписываться не у кого."""
    if not ctx.kernel_module_exists_atomic(INFERENCE):
        return None
    for unname, subscription in state.INFERENCE_SUBSCRIPTIONS:
        ctx.kernel_call_module_function_atomic(INFERENCE, unname, subscription)
    return None
