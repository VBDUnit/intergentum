# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Фаза генерации агента (ТЗ 2.2д §6; решение владельца 29.10: признак — в мете агента). Полулокальный ключ меты
активности агента `inference.phase`: `preparing` — выбор провайдера, сборка запроса и политика конвертации
(эффекторы; ставится, как только задача решила, что генерация нужна — с этого момента её можно остановить), `sending` —
соединение и отправка, `prefill` — запрос принят, первого токена нет (модель читает контекст), `receiving` — токены
идут, `waiting_retry` — сбой, ждём повтора; генерации нет — ключа нет. `inference.phase_progress` — доля фазы от 0 до 1,
если провайдер её даёт (событие разборщика `{'kind': 'progress', 'fraction'}`); смена фазы его снимает.

`queued` — ждёт места у провайдера: предел одновременных генераций (`max_parallel`, решение владельца 10.11).

`inference.generation_failed` — след провала генерации (решение владельца 10.11, трасса `stable`): словарь `kind` (вид
сбоя политики ретрая), `provider`, `model`, `attempts`, `detail` (начало ответа мира, до `FAILURE_DETAIL` знаков).
Ставится, когда генерация оставлена (окончательный отказ или исчерпанные повторы), снимается удачной генерацией.
В ленту агента след не пишется: новое сообщение снова позвало бы генерацию, и при мёртвом провайдере вышел бы круг.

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
QUEUED = 'queued'
FAILURE_KEY = 'inference.generation_failed'
#: Сколько знаков ответа мира кладётся в след провала: тело ошибки провайдера уже обрезано до `BODY_HEAD` (192)
#: знаков, текст исключения сети короче; запас — на префикс исключения перед телом.
FAILURE_DETAIL = 256


def _meta(ctx, agent_id):
    activity = ctx.kernel_find_activity_atomic(agent_id)
    return activity.meta if activity is not None else None


def set_phase(ctx, agent_id, value):
    meta = _meta(ctx, agent_id)
    if meta is None:
        return
    meta.try_delete(AREA_SEMILOCAL, PROGRESS_KEY)
    meta.set(AREA_SEMILOCAL, PHASE_KEY, value)


def current(ctx, agent_id):
    """Фаза генерации агента или `None` — генерации нет (агента нет — тоже `None`)."""
    meta = _meta(ctx, agent_id)
    return meta.try_get(AREA_SEMILOCAL, PHASE_KEY)[1] if meta is not None else None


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


def set_failure(ctx, agent_id, kind, provider, model, attempts, detail):
    meta = _meta(ctx, agent_id)
    if meta is not None:
        meta.set(AREA_SEMILOCAL, FAILURE_KEY, {'kind': kind, 'provider': provider, 'model': model,
                                                'attempts': attempts, 'detail': str(detail)[:FAILURE_DETAIL]})


def clear_failure(ctx, agent_id):
    meta = _meta(ctx, agent_id)
    if meta is not None:
        meta.try_delete(AREA_SEMILOCAL, FAILURE_KEY)
