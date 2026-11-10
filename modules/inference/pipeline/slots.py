# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Предел одновременных генераций к провайдеру (решение владельца 10.11, трасса `stable`: четыре генерации разом к
одному LM Studio на модели 27B — движок упал, граф встал). Настройка провайдера `max_parallel`: `0` — без предела; не
задана — по размещению (`providers/manager.py::PARALLEL_BY_PLACEMENT`: локальный — 1, облачный — без предела).

Место — `AsyncSemaphore` слоя на провайдера, занимается на одну попытку (сборка запроса, отправка, поток) и
отпускается до паузы перед повтором: ждущий повтора место не держит. Ждущий места — в фазе `queued`, ожидание — по
Правилу 3 (квант + актуальность: жива ли жизнь модуля и агент). Предел сменился (перечитаны настройки) — новый
семафор; держатели прежнего отпускают прежний: на время смены у провайдера может идти больше генераций, чем новый
предел, но не больше старого и нового вместе."""
from sync.async_floor import AsyncSemaphore
from sync.errors import WaitExhaustedError
from modules.inference import state
from modules.inference.pipeline import phase

#: Ждущий отказался от места: жизнь модуля сменилась или агента нет — генерации не будет.
GONE = object()


def _gate(provider):
    """Семафор провайдера под его нынешний предел или `None` — без предела."""
    limit = provider.max_parallel
    if limit <= 0:
        return None
    candidate = AsyncSemaphore(limit, name=f'inference.slots:{provider.name}')

    def keep(found, value):
        if found and value[0] == limit:
            return True, value
        return True, (limit, candidate)
    state.SLOTS.update_or_remove(provider.name, keep)
    found, value = state.SLOTS.try_get(provider.name)
    return value[1] if found and value[0] == limit else candidate


async def take(ctx, agent_id, provider):
    """Занять место у провайдера → семафор (отпустить после попытки), `None` — предела нет, `GONE` — ждать незачем."""
    gate = _gate(provider)
    if gate is None:
        return None
    if gate.try_acquire():
        return gate
    epoch = state.EPOCH.get()
    phase.set_phase(ctx, agent_id, phase.QUEUED)

    def alive():
        return state.EPOCH.get() == epoch and ctx.kernel_activity_exists_atomic(agent_id)
    try:
        await gate.acquire(alive)
    except WaitExhaustedError:
        return GONE
    return gate
