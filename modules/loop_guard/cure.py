# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Исполнитель такта (П2–П3 канона; ТЗ §5): задача модуля, одна на агента и такт. Шаги такта — по порядку политики
(обрыв → сверло → сэмплинг → пломба последней: пломба будит генерацию сама). Перед каждым шагом — сверка: жизнь мира
та же (снимок не загружали), агент жив; на паузе мира — ждать снятия. Лечения нет (модуль инференса не загружен) —
замена по `fallback` или пропуск шага, INFO `loop_guard.treatment_fallback`.

Стадия для окна: `treating` с видом самого заметного шага такта (пломба > сверло > градусник), по концу такта —
инцидент «лечение кончилось, окно наблюдения открыто»; остановка — `stopped`."""
from kernel.notifications import SEVERITY_INFO
from modules.loop_guard import policy, stages, state, treatments
from modules.loop_guard.treatments.base import Cure

#: Что показывать окну, если в такте несколько заметных шагов: самое «мультяшное» первым.
BADGE_ORDER = ('ambulance', 'cat', 'pill', 'drill', 'thermometer')


def _badge(steps):
    badges = {treatments.REGISTRY[step.name].badge for step in steps}
    return next((badge for badge in BADGE_ORDER if badge in badges), None)


def _alive(ctx, agent_id, epoch):
    return state.EPOCH.get() == epoch and state.CTX is ctx and ctx.kernel_activity_exists_atomic(agent_id)


async def run(ctx, agent_id, verdict, number, tact, epoch):
    activity = ctx.kernel_find_activity_atomic(agent_id)
    if activity is None or not _alive(ctx, agent_id, epoch):
        return
    chosen, _observe = policy.of(activity)
    steps = chosen.ladder[min(tact, len(chosen.ladder) - 1)]
    found, incident = state.INCIDENTS.try_get(agent_id)
    cure = Cure(ctx, agent_id, verdict, number, tact, incident.used if found else ())
    stages.put(ctx, agent_id, stages.TREATING, number, _badge(steps), tact + 1, len(chosen.ladder))
    for step in steps:
        if ctx.kernel_is_world_paused_atomic():
            await ctx.kernel_wait_world_resumed_async()
        if not _alive(ctx, agent_id, epoch):
            return
        treatment = treatments.REGISTRY[step.name]
        if not treatment.available(ctx):
            replacement = treatments.REGISTRY.get(treatment.fallback) if treatment.fallback else None
            ctx.kernel_notify_atomic(SEVERITY_INFO, 'loop_guard.treatment_fallback',
                                     f'агент {agent_id.value}: лечению {treatment.name} не хватает '
                                     f'{", ".join(treatment.needs)} — '
                                     + (f'вместо него {replacement.name}' if replacement else 'шаг пропущен'))
            if replacement is None:
                continue
            treatment = replacement
        if step.name == 'stop':
            stages.put(ctx, agent_id, stages.STOPPED, number, 'ambulance', tact + 1, len(chosen.ladder))
        await treatment.apply(cure, step)
        if cure.stopped:
            state.INCIDENTS.try_remove(agent_id)
            return
    state.INCIDENTS.update_or_remove(
        agent_id, lambda present, value: (present, value.tact_done(cure.used) if present and value.number == number
                                          else value))
