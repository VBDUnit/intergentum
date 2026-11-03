# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обработчики публичных событий инференса (арх §16) — единственный легальный канал учёта (косвенные измерения по
событиям лент запрещены, концепт).

Решение владельца 02.11: всё по финалу. `before_send` — запомнить оценку токенов сборки (фолбэк, если провайдер точных
строк не отдал); `after_receive_completed` / `after_receive_interrupted` — паспорт генерации → натуральные виды →
начисление. `after_send`, `before_receive` — ничего (TTFT — метрика инференса, не затрата).

Обработчик зовёт задача генерации инференса синхронно, в своём кадре: начисление уходит задачей этого модуля
(полулокальные ключи пишутся от его имени — `accounting`). Обработчик быстрый: разбор словаря и постановка задачи."""
from modules.budget_control import accounting, state

INFERENCE = 'inference'
PROVIDER_LIST = 'inference_get_provider_list'


def on_before_send(payload):
    if state.CTX is None or not state.SETTINGS.metrics.enabled:
        return
    tokens = payload.get('tokens') or {}
    estimate = sum(value for value in tokens.values() if isinstance(value, int) and not isinstance(value, bool))
    state.SENT.set(payload.get('activity_id'), estimate)


def _closed(payload, interrupted):
    ctx = state.CTX
    if ctx is None or not state.SETTINGS.metrics.enabled:
        return
    agent_id = payload.get('activity_id')
    found, estimate = state.SENT.try_remove(agent_id)
    deltas = accounting.deltas_of(payload.get('usage') or {}, interrupted, estimate if found else 0)
    provider = payload.get('provider') or 'unknown'
    ctx.kernel_spawn_task_non_atomic(record_async, ctx, agent_id, provider, deltas,
                                     name=f'budget_control.record {provider}')


def on_completed(payload):
    _closed(payload, False)


def on_interrupted(payload):
    _closed(payload, True)


def placement_of(ctx, provider):
    """Размещение провайдера по публичной функции инференса (обязательная процедура 060); не узнать — `None`."""
    if not ctx.kernel_module_exists_atomic(INFERENCE):
        return None
    functions = {item.name: item for item in ctx.kernel_get_module_public_functions_atomic(INFERENCE)}
    if PROVIDER_LIST not in functions:
        return None
    for item in ctx.kernel_call_module_function_atomic(INFERENCE, PROVIDER_LIST):
        if item.get('name') == provider:
            return item.get('placement')
    return None


async def record_async(ctx, agent_id, provider, deltas):
    accounting.record(ctx, agent_id, provider, placement_of(ctx, provider), deltas)
