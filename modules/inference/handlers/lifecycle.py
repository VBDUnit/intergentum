# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Жизненный цикл (арх §4, §6.4, §8б, §14, §16; ТЗ 2.2 §2.2–§2.3, §2.9, вердикты И9, И12). Все обработчики синхронные:
только решение и постановка задач.

- «Перед удалением» агента: задача генерации отменяется (поток закроется `abort` в её `finally`), замок снимается,
  банк метрик умирает с агентом.
- «Все модули загружены»: работа модуля начинается — сторож оборванного стриминга и глобальная провайдера по
  умолчанию (пишется, только если её ещё нет: дочерний мир наследует родительскую).
- «Загрузка снимка началась»: новая жизнь мира — эпоха сдвигается, идущие генерации отменяются (их задачи в новую
  ленту не пишут), замки, потоки, отложенные и сироты прошлой жизни забываются.
- Рождение агента при вливании (`restored`): агент — в переоценку.
- «Загрузка снимка кончилась»: переоценка влитых агентов задачей — поток, оборванный снимком, — сирота сторожа;
  заполненный слот отработавшего `finish_task` (метка слота) — завершение агента; иначе — гейт по актуальной ленте.
- «Мир снял паузу» (событие ядра, вердикт 12 к отчёту 2.2): фору сторожа `watchdog_pause_grace_sec` получают все
  открытые потоки — и те, к которым на паузе не пришло ни одной порции (арх §8б)."""
from modules.inference import state
from modules.inference.build import view
from modules.inference.metrics import bank
from modules.inference.pipeline import gate, phase, watchdog
from modules.inference.providers import selection
from modules.inference.pipeline.answer import TOKEN_RECEIVING_KEY
from modules.inference.tools import finish_task

DEFAULT_PROVIDER_GLOBAL = 'default_inference_provider'
LMSTUDIO_PRESET_GLOBAL = 'inference_lmstudio_preset'
LMSTUDIO_PRESET_URL = 'http://localhost:1234/v1'


def on_activity_deleting(payload):
    _found, entry = state.TASKS.try_remove(payload.activity_id)
    if entry is not None:
        entry[0].request_stop(entry[1])
    state.LOCKS.try_remove(payload.activity_id)
    state.BANKS.try_remove(payload.activity_id)
    state.CONTINUE.try_remove(payload.activity_id)
    return None


def on_all_modules_loaded(payload):
    ctx = state.CTX
    if state.WATCHDOG is None:
        state.WATCHDOG = ctx.kernel_spawn_task_non_atomic(watchdog.run, ctx, name='inference.watchdog')
    ctx.kernel_spawn_task_non_atomic(warm_model_lists, ctx, name='inference.models_warm')
    found, _value = ctx.kernel_global_try_get_atomic(DEFAULT_PROVIDER_GLOBAL)
    if not found:
        ctx.kernel_global_set_atomic(DEFAULT_PROVIDER_GLOBAL, state.PROVIDERS.default)
    found, _value = ctx.kernel_global_try_get_atomic(LMSTUDIO_PRESET_GLOBAL)
    if not found:
        provider = state.PROVIDERS.get('lmstudio')
        available = (provider is not None and provider.enabled and provider.dialect == 'lmstudio'
                     and provider.placement == 'local' and provider.base_url == LMSTUDIO_PRESET_URL)
        ctx.kernel_global_set_atomic(LMSTUDIO_PRESET_GLOBAL, LMSTUDIO_PRESET_URL if available else '')
    return None


async def warm_model_lists(ctx):
    """Списки моделей поставщиков — сразу после загрузки (решение владельца 03.11): окно модели нужно роли уже при
    рождении первого агента. Неответ — WARNING опроса и память неудачи, как у опроса генерации."""
    now = bank.now(ctx)
    await state.PROVIDERS.refresh_remote(ctx)
    await selection.discover(ctx, selection.lists_to_warm(now), now, warm=True)


def on_snapshot_loading(payload):
    state.EPOCH.increment()
    for _agent, (control, handle) in state.TASKS.snapshot():
        control.request_stop(handle)
    for collection in (state.TASKS, state.LOCKS, state.STREAMS, state.ORPHANS, state.PAUSED,
                       state.RESTORED):
        collection.clear()
    return None


def on_agent_restored(payload):
    """Подписка на рождение агента: при вливании снимка — в переоценку (обычное рождение разбирает `feed`)."""
    if payload.activity_id is not None and payload.restored:
        state.RESTORED.set(payload.activity_id, True)
    return None


def on_world_resumed(payload):
    for _agent, record in state.STREAMS.snapshot():
        record.saw_pause = True
    return None


def on_snapshot_loaded(payload):
    ctx = state.CTX
    ctx.kernel_spawn_task_non_atomic(reassess, ctx, name='inference.reassess')
    return None


async def reassess(ctx):
    timeout = state.SETTINGS.generation.watchdog_timeout_sec
    for agent_id in state.RESTORED.keys_snapshot():
        state.RESTORED.try_remove(agent_id)
        if not ctx.kernel_activity_exists_atomic(agent_id):
            continue
        phase.clear(ctx, agent_id)                       # фаза из снимка — чужой жизни генерации
        orphaned = False
        finished = False
        for message in ctx.kernel_get_feed_snapshot_non_atomic(agent_id).messages:
            values = view.meta(message)
            if view.is_own(message, agent_id, values) and values.get(TOKEN_RECEIVING_KEY) is True:
                state.ORPHANS.set((agent_id, message.id), ctx.kernel_create_stopwatch_atomic(timeout))
                orphaned = True
            if values.get(view.ANSWER_KEY) is True and message.chunks and values.get(finish_task.FINISHED_KEY) is True:
                finished = True                          # слот отработавшего finish_task (его метка; отказ — не финал)
        if finished:
            finish_task.on_filled(ctx, agent_id)
        elif not orphaned:
            gate.consider(ctx, agent_id)

