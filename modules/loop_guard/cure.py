# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Исполнитель такта (П2–П3 канона; ТЗ §5): задача модуля, одна на агента и такт. Шаги такта — по порядку политики
(обрыв → сверло → сэмплинг → пломба последней: пломба будит генерацию сама). Перед каждым шагом — сверка: жизнь мира
та же (снимок не загружали), агент жив; на паузе мира — ждать снятия. Лечения нет (модуль инференса не загружен) —
замена по `fallback` или пропуск шага, INFO `loop_guard.treatment_fallback`. Лестница — ветка инцидента
(`think` для петель размышлений, если политика её описала), иначе основная.

Стадия для окна: `treating` с видом самого заметного шага такта (пломба > сверло > градусник), по концу такта —
инцидент «лечение кончилось, окно наблюдения открыто»; остановка — `stopped`."""
from kernel.notifications import SEVERITY_INFO
from modules.loop_guard import policy, stages, state, treatments
from modules.loop_guard.treatments.base import Cure

#: Счётчик ситуаций зацикливания агента (П, канон §15).
COUNT_KEY = 'loop_incidents_count'
#: Что показывать окну, если в такте несколько заметных шагов: самое «мультяшное» первым.
BADGE_ORDER = ('ambulance', 'cat', 'pill', 'restart', 'drip', 'drill', 'thermometer')


def _badge(steps):
    badges = {treatments.REGISTRY[step.name].badge for step in steps}
    return next((badge for badge in BADGE_ORDER if badge in badges), None)


def _alive(ctx, agent_id, epoch):
    return state.EPOCH.get() == epoch and state.CTX is ctx and ctx.kernel_activity_exists_atomic(agent_id)


async def run(ctx, agent_id, verdict, number, tact, epoch):
    counter = state.CURING                               # счётчик этой жизни модуля: `reset` заводит новый
    counter.increment()
    try:
        await _run(ctx, agent_id, verdict, number, tact, epoch)
    finally:
        counter.decrement()


async def _run(ctx, agent_id, verdict, number, tact, epoch):
    if not _alive(ctx, agent_id, epoch):
        return
    activity = ctx.kernel_find_activity_atomic(agent_id)
    if activity is None:
        return
    chosen, _observe = policy.of(activity)
    found, incident = state.INCIDENTS.try_get(agent_id)
    steps, pivoted = _steps(ctx, activity, chosen, tact, incident if found else None)
    tacts = len(chosen.ladder_of(incident.branch if found else ''))
    cure = Cure(ctx, agent_id, verdict, number, tact, chosen, incident.used if found else ())
    stages.put(ctx, agent_id, stages.TREATING, number, _badge(steps), tact + 1, tacts)
    for step in steps:
        if ctx.kernel_is_world_paused_atomic():
            await ctx.kernel_wait_world_resumed_async()
        if not _alive(ctx, agent_id, epoch):
            return
        treatment = treatments.REGISTRY[step.name]
        missing = treatment.missing(cure)
        if missing:
            replacement = treatments.REGISTRY.get(treatment.fallback) if treatment.fallback else None
            ctx.kernel_notify_atomic(SEVERITY_INFO, 'loop_guard.treatment_fallback',
                                     f'агент {agent_id.value}: лечению {treatment.name} не хватает {missing} — '
                                     + (f'вместо него {replacement.name}' if replacement else 'шаг пропущен'))
            if replacement is None or replacement.missing(cure):
                continue
            treatment = replacement
        if step.name == 'stop':
            stages.put(ctx, agent_id, stages.STOPPED, number, 'ambulance', tact + 1, tacts)
        await treatment.apply(cure, step)
        if cure.stopped:
            state.INCIDENTS.try_remove(agent_id)
            return
    state.INCIDENTS.update_or_remove(
        agent_id, lambda present, value: (present, value.tact_done(cure.used, cure.armed, pivoted)
                                          if present and value.number == number else value))


def _steps(ctx, activity, chosen, tact, incident):
    """Шаги такта → `(шаги, была ли реакция на ситуационную петлю)`.

    - Ситуационная петля (П3): рецидив после сверла на потолке силы — сверлить дальше бессмысленно: вместо сверла и
      пломбы такта — реакция политики `situational` (один раз на инцидент; такт остановки не подменяется).
    - Хроник (П2): открытие инцидента у агента, чей счётчик ситуаций дошёл до `chronic_after`, — сперва правило
      `chronic` (сдвиг базы агента), потом такт."""
    ladder = chosen.ladder_of(incident.branch if incident is not None else '')
    steps = tuple(ladder[min(tact, len(ladder) - 1)])
    pivoted = False
    if incident is not None and incident.armed and not incident.pivoted and chosen.situational \
            and not any(step.name == 'stop' for step in steps):
        kept = tuple(step for step in steps if not step.name.startswith(('drill_', 'fill_')))
        steps = kept + tuple(chosen.situational)          # реакция — пломба, ей место последней
        pivoted = True
    if tact == 0 and chosen.chronic and chosen.chronic_after:
        found, count = activity.meta.find_visible(COUNT_KEY)
        if found and isinstance(count, int) and count >= chosen.chronic_after:
            steps = tuple(chosen.chronic) + steps
    return steps, pivoted
