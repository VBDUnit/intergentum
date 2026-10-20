# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сторож оборванного стриминга (арх инференса §6.4, §8б; ТЗ 2.2 §2.9–§2.10): фоновая задача модуля, такт —
`[generation].watchdog_period_sec` по секундомеру ядра (пауза мира такт замораживает: на паузе сторож не считает).
Один механизм на три беды — обрыв сети, смерть движка, восстановление из снимка.

Открытый поток (`state.STREAMS`) молчит дольше `watchdog_timeout_sec` рабочих секунд (поток, переживший паузу, —
ещё и фору `watchdog_pause_grace_sec`; отмечает событие ядра «сняли паузу») → его задача отменяется с пометкой «сторож»: она снимает отмену, пишет
`interrupted` и М-5 и идёт в свою политику ретрая (счёт попыток, бэкофф, судьба полуответа — общие с обрывом сети). Сообщение, влитое из снимка с
`token_receiving = true` (потока нет — прошлая жизнь), — сирота (`state.ORPHANS`): срок от загрузки, по сроку —
`interrupted`, М-5 и та же политика; сирота без единой порции удаляется."""
from kernel.activities import MessageNotFoundError
from kernel.clock import ClockWaitAbandonedError
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.notifications import SEVERITY_WARNING
from modules.inference import state
from modules.inference.pipeline import gate
from modules.inference.pipeline.answer import INTERRUPTED_KEY, TOKEN_RECEIVING_KEY, USAGE_KEY

POLICY_LEAVE = 'leave'
HALF_DROP = 'drop'
POLICY_CONTINUATION = 'continuation'


async def run(ctx):
    """Такт сторожа, пока модуль жив (выгрузка сбрасывает состояние — ожидание бросается, задача кончается)."""
    tick = ctx.kernel_create_stopwatch_atomic(state.SETTINGS.generation.watchdog_period_sec)
    while True:
        try:
            await tick.wait_async(sanity=lambda: state.CTX is ctx)
        except ClockWaitAbandonedError:
            return
        tick.restart()
        check(ctx)


def check(ctx):
    settings = state.SETTINGS.generation
    for agent_id, record in state.STREAMS.snapshot():
        limit = settings.watchdog_timeout_sec + (settings.watchdog_pause_grace_sec if record.saw_pause else 0)
        if record.stopwatch.elapsed >= limit:
            _cut(ctx, agent_id, record)
    for (agent_id, message_id), stopwatch in state.ORPHANS.snapshot():
        if stopwatch.expired:
            state.ORPHANS.try_remove((agent_id, message_id))
            _orphan(ctx, agent_id, message_id)


def _cut(ctx, agent_id, record):
    found, entry = state.TASKS.try_get(agent_id)
    if not found or not state.STREAMS.contains(agent_id):
        return
    if not state.WATCHDOG_HITS.try_add(agent_id, True):
        return                                         # уже режем этот поток
    ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.watchdog_interrupted',
                             f'сторож оборвал молчащий поток (агент {agent_id.value})')
    _token, handle = entry
    handle.cancel()                                    # задача увидит пометку и уйдёт в политику ретрая сама


def _orphan(ctx, agent_id, message_id):
    if not ctx.kernel_activity_exists_atomic(agent_id):
        return
    try:
        message = ctx.kernel_get_message_atomic(agent_id, message_id)
    except MessageNotFoundError:
        return                                          # сообщение уже убрали (сжатие, правка) — закрывать нечего
    ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.watchdog_interrupted',
                             f'сторож закрыл поток прошлой жизни мира, влитый из снимка (агент {agent_id.value})')
    if not message.chunk_count_non_atomic():
        ctx.kernel_remove_message_atomic(agent_id, message_id)     # ни одной порции — пустой ответ следов не оставляет
        _retry(ctx, agent_id, None)
        return
    message.meta.set_many(AREA_SEMILOCAL, [(TOKEN_RECEIVING_KEY, False), (USAGE_KEY, {'interrupted_by': 'watchdog'}),
                                           (INTERRUPTED_KEY, True)])
    _retry(ctx, agent_id, message_id)


def _retry(ctx, agent_id, message_id):
    if state.CTX is not ctx or not ctx.kernel_activity_exists_atomic(agent_id):
        return
    generation = state.SETTINGS.generation
    if generation.retry_policy == POLICY_LEAVE:
        return
    if message_id is not None and generation.half_answer_on_retry == HALF_DROP \
            and generation.retry_policy != POLICY_CONTINUATION:
        ctx.kernel_remove_message_atomic(agent_id, message_id)     # continuation полуответ доделывает
    gate.consider(ctx, agent_id)
