# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стадии болезни для окна (ТЗ §9; решение владельца 12.11: агент «ебанулся» — показать, что ебанулся). Полулокальная
мета агента `loop_guard.stage` — словарь: `state` (`looping` / `treating` / `healed` / `stopped`), `treatment` (как
выглядит лечение: `pill`, `drill`, `thermometer`, `ambulance` …), `tact` и `tacts`, `caption` (подпись из банка),
`incident`. Окно рисует стадию спрайтами; в режиме «только смотреть» стадий нет."""
from kernel.clock.errors import ClockWaitAbandonedError
from kernel.entities.meta import AREA_SEMILOCAL
from modules.loop_guard import state, texts

STAGE_KEY = 'loop_guard.stage'
LOOPING = 'looping'
TREATING = 'treating'
HEALED = 'healed'
STOPPED = 'stopped'


def put(ctx, agent_id, stage, incident, treatment=None, tact=None, tacts=None):
    activity = ctx.kernel_find_activity_atomic(agent_id)
    if activity is None:
        return
    _index, caption = texts.choose(f'caption_{stage}') if texts.variants(f'caption_{stage}') else (0, '')
    activity.meta.set(AREA_SEMILOCAL, STAGE_KEY, {'state': stage, 'treatment': treatment, 'tact': tact,
                                                  'tacts': tacts, 'caption': caption, 'incident': incident})


def current(ctx, agent_id):
    activity = ctx.kernel_find_activity_atomic(agent_id)
    if activity is None:
        return None
    found, value = activity.meta.find_visible(STAGE_KEY)
    return value if found and isinstance(value, dict) else None


def clear(ctx, agent_id, incident):
    """Снять стадию, если она всё ещё про этот инцидент (новая болезнь своё не отдаёт)."""
    stage = current(ctx, agent_id)
    if stage is not None and stage.get('incident') == incident:
        ctx.kernel_find_activity_atomic(agent_id).meta.try_delete(AREA_SEMILOCAL, STAGE_KEY)


async def hold_healed(ctx, agent_id, incident):
    """«Вылечен» держится `[stages].healed_hold_sec` рабочих секунд, потом метка снимается."""
    epoch = state.EPOCH.get()
    stopwatch = ctx.kernel_create_stopwatch_atomic(state.SETTINGS.stages.healed_hold_sec)
    try:
        await stopwatch.wait_async(sanity=lambda: state.EPOCH.get() == epoch
                                   and ctx.kernel_activity_exists_atomic(agent_id))
    except ClockWaitAbandonedError:
        return                                           # агента нет или мир сменился — снимать нечего
    if state.EPOCH.get() == epoch:
        stage = current(ctx, agent_id)
        if stage is not None and stage.get('state') == HEALED:
            clear(ctx, agent_id, incident)
