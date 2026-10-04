# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""События воркеров и пулов воркеров (ТЗ 1.11г §1 п.17; записка `design_multimodal_manager.md` §1.3–§1.4).

Все — «вне замка»: их эмитит асинхронный код воркера и пула. В нагрузке — имя пула (`None` у одиночного воркера),
имя воркера, исход задачи или причина. Пока подписчиков нет, эмит ничего не стоит: нагрузка ленивая.
"""
import dataclasses

from kernel.events import SCOPE_OUTSIDE_LOCK, EventPayload, declare_event_kind

WORKER_STARTED = declare_event_kind('worker_started_non_atomic', SCOPE_OUTSIDE_LOCK,
                                    'воркер запущен (процесс поднят при первой задаче)')
WORKER_DIED = declare_event_kind('worker_died_non_atomic', SCOPE_OUTSIDE_LOCK,
                                 'воркер упал (процесс умер или нарушил протокол)')
WORKER_STOPPED = declare_event_kind('worker_stopped_non_atomic', SCOPE_OUTSIDE_LOCK,
                                    'воркер остановлен намеренно (остановкой или убийством по таймауту задачи)')
WORKER_DISCARDED = declare_event_kind('worker_discarded_non_atomic', SCOPE_OUTSIDE_LOCK,
                                      'пул списал воркер (причина — в нагрузке)')
WORKER_TASK_STARTED = declare_event_kind('worker_task_started_non_atomic', SCOPE_OUTSIDE_LOCK,
                                         'воркер начал задачу')
WORKER_TASK_FINISHED = declare_event_kind('worker_task_finished_non_atomic', SCOPE_OUTSIDE_LOCK,
                                          'воркер закончил задачу (исход — в нагрузке)')
WORKER_ACQUIRED = declare_event_kind('worker_acquired_non_atomic', SCOPE_OUTSIDE_LOCK,
                                     'пул выдал воркер под задачу или аренду')
WORKER_RELEASED = declare_event_kind('worker_released_non_atomic', SCOPE_OUTSIDE_LOCK,
                                     'воркер возвращён в пул')

WORKER_EVENTS = (WORKER_STARTED, WORKER_DIED, WORKER_STOPPED, WORKER_DISCARDED, WORKER_TASK_STARTED,
                 WORKER_TASK_FINISHED, WORKER_ACQUIRED, WORKER_RELEASED)

#: Причины списания воркера пулом.
REASON_LEFTOVERS = 'leftovers'
REASON_LEAKED = 'leaked'
REASON_CLEAR_FAILED = 'clear_failed'
REASON_MAX_LEASES = 'max_leases'
REASON_EXPIRED = 'expired'
#: Причины намеренной остановки воркера.
REASON_STOP = 'stop'
REASON_TIMEOUT = 'timeout'


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class WorkerEventPayload(EventPayload):
    """Пул (`None` у одиночного воркера), воркер, исход задачи (`status`) или причина (`reason`)."""

    pool: str | None = None
    worker: str = ''
    status: str | None = None
    reason: str | None = None


def emit_worker_event(kernel, name, *, pool, worker, status=None, reason=None):
    """Эмит события воркера или пула; нагрузка собирается, только если есть подписчики."""
    kernel.events.kernel_emit_lazy_non_atomic(
        name, lambda: WorkerEventPayload(pool=pool, worker=worker, status=status, reason=reason))


def notification_code(event_name):
    """Код оповещения о событии пула: `workers.<имя события без постфикса>`."""
    return 'workers.' + event_name.removesuffix('_non_atomic')
