# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""«Все модули загружены» (арх §4: `init` — подготовка, не работа): бюджет корневой комнаты по умолчанию и тики —
условий сброса и слепков — задачами модуля. Тики меряют срок секундомером ядра (пауза мира его замораживает: на паузе
трат нет — проверять и слепить нечего, арх §8б); после снятия паузы edge-механика отрабатывает пропущенное."""
from kernel.clock.errors import ClockWaitAbandonedError
from kernel.entities.meta import AREA_GLOBAL
from modules.budget_control import periods, state

ROOT_BUDGET_KEY = 'budget.usd'


def on_all_loaded(payload):
    ctx = state.CTX
    if ctx is None:
        return None
    usd = state.SETTINGS.defaults.root_budget_usd
    main = ctx.kernel_get_main_room_atomic()
    if usd > 0 and main is not None:
        room = ctx.kernel_find_activity_atomic(main)
        if room is not None and not room.meta.has(AREA_GLOBAL, ROOT_BUDGET_KEY):
            room.meta.set(AREA_GLOBAL, ROOT_BUDGET_KEY, float(usd))
    state.RUNNING.set(1)
    state.TASKS.append(ctx.kernel_spawn_task_non_atomic(reset_loop_async, ctx, name='budget_control.reset_tick'))
    if state.SETTINGS.snapshots.enabled:
        state.TASKS.append(ctx.kernel_spawn_task_non_atomic(snapshot_loop_async, ctx,
                                                            name='budget_control.snapshot_tick'))
    return None


async def _sleep(ctx, seconds):
    """Квант тика; выгрузка (флаг снят) обрывает ожидание — штатный выход, не ошибка."""
    try:
        await ctx.kernel_create_stopwatch_atomic(max(1, seconds)).wait_async(
            sanity=lambda: state.RUNNING.get() == 1)
    except ClockWaitAbandonedError:
        return


async def reset_loop_async(ctx):
    while state.RUNNING.get() == 1:
        await _sleep(ctx, state.SETTINGS.reset.tick_period)
        if state.RUNNING.get() != 1:
            return
        state.LAST_TICK.set(int(periods.now(ctx).timestamp()))
        await periods.tick_async(ctx)


async def snapshot_loop_async(ctx):
    while state.RUNNING.get() == 1:
        await _sleep(ctx, state.SETTINGS.snapshots.period)
        if state.RUNNING.get() == 1:
            await periods.snapshot_async(ctx)
