# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фаза генерации агента (ТЗ 2.2д §6; решение владельца 29.10: признак — в мете агента). Полулокальный ключ меты
активности агента `inference.phase`: `preparing` — сборка запроса и политика конвертации (эффекторы), `sending` —
соединение и отправка, `prefill` — запрос принят, первого токена нет (модель читает контекст), `receiving` — токены
идут, `waiting_retry` — сбой, ждём повтора; генерации нет — ключа нет. `inference.phase_progress` — доля фазы от 0 до 1,
если провайдер её даёт (событие разборщика `{'kind': 'progress', 'fraction'}`); смена фазы его снимает.

Пишет только задача генерации агента (одна на агента). Агента нет — писать некуда, молча: его удалили, это не сбой.
Мета агента едет в снимок — при вливании снимка фазу снимает переоценка (`handlers/lifecycle.py::reassess`)."""
from kernel.entities.meta import AREA_SEMILOCAL

PHASE_KEY = 'inference.phase'
PROGRESS_KEY = 'inference.phase_progress'
PREPARING = 'preparing'
SENDING = 'sending'
PREFILL = 'prefill'
RECEIVING = 'receiving'
WAITING_RETRY = 'waiting_retry'


def _meta(ctx, agent_id):
    activity = ctx.kernel_find_activity_atomic(agent_id)
    return activity.meta if activity is not None else None


def set_phase(ctx, agent_id, value):
    meta = _meta(ctx, agent_id)
    if meta is None:
        return
    meta.try_delete(AREA_SEMILOCAL, PROGRESS_KEY)
    meta.set(AREA_SEMILOCAL, PHASE_KEY, value)


def set_progress(ctx, agent_id, fraction):
    meta = _meta(ctx, agent_id)
    if meta is not None:
        meta.set(AREA_SEMILOCAL, PROGRESS_KEY, min(max(float(fraction), 0.0), 1.0))


def clear(ctx, agent_id):
    meta = _meta(ctx, agent_id)
    if meta is None:
        return
    meta.try_delete(AREA_SEMILOCAL, PROGRESS_KEY)
    meta.try_delete(AREA_SEMILOCAL, PHASE_KEY)
