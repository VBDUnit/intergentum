# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Универсальный воркер и пул воркеров (заход 1.11в, допил 1.11г; ТЗ `TZ_phase1_11c_worker_pool.md`,
`TZ_phase1_11d_multimodal_manager.md` §2.2; записки `design_worker_pool.md`, `design_multimodal_manager.md` §1):
выполнить функцию в отдельном процессе, не зная, что это за функция.

Слой 1 — воркер: `RemoteWorker` (бэкенды `ProcessWorkerBackend` / `InProcessWorkerBackend`), задачи вызова, завершения
и удалённых объектов, ответы — виды структурного слоя; исполнитель `WorkerExecutor` и сторона исполнения `WorkerSide`
на стороне воркера без ядра. Слой 2 — пул `RemoteWorkerPool` поверх `sync.AsyncObjectPool`: задачи, аренда
`WorkerLease`, лимит по ключу, события. Что за функции и объекты он исполняет, пакет не знает.
"""
from kernel.settings import LEFTOVER_DISCARD, LEFTOVER_WARN
from kernel.workers.errors import (RemoteCallableError, RemoteLeaseExpiredError, RemoteObjectError,
                                   RemoteProtocolError, RemoteTaskError, RemoteTaskTimeoutError, RemoteWorkerBusyError,
                                   RemoteWorkerDiedError, RemoteWorkerError, RemoteWorkerPoolClosedError,
                                   RemoteWorkerStoppedError)
from kernel.workers.events import (WORKER_ACQUIRED, WORKER_DIED, WORKER_DISCARDED, WORKER_EVENTS, WORKER_RELEASED,
                                   WORKER_STARTED, WORKER_STOPPED, WORKER_TASK_FINISHED, WORKER_TASK_STARTED,
                                   WorkerEventPayload)
from kernel.workers.executor import WorkerExecutor, WorkerSide, is_worker_process, mark_progress
from kernel.workers.pool import RemoteWorkerPool, WorkerLease
from kernel.workers.tasks import (CallablePath, CallTask, ExitTask, ObjectsCleared, RemoteObjectRef, TaskFailure, TaskResult,
                                  WorkerTask)
from kernel.workers.worker import (MODE_IN_PROCESS, MODE_PROCESS, OUTCOME_BROKEN, OUTCOME_DIED, OUTCOME_FAILED,
                                   OUTCOME_OK, OUTCOME_TIMEOUT, STOP_EMERGENCY, STOP_GRACEFUL, STOP_HYBRID,
                                   InProcessWorkerBackend, ProcessWorkerBackend, RemoteWorker, TaskOutcome,
                                   WorkerBackend)

__all__ = [
    'RemoteWorker', 'WorkerBackend', 'ProcessWorkerBackend', 'InProcessWorkerBackend', 'TaskOutcome',
    'RemoteWorkerPool', 'WorkerLease', 'WorkerTask', 'CallTask', 'ExitTask', 'TaskResult', 'TaskFailure',
    'RemoteObjectRef', 'ObjectsCleared', 'CallablePath', 'WorkerExecutor', 'WorkerSide', 'is_worker_process', 'mark_progress',
    'MODE_PROCESS', 'MODE_IN_PROCESS', 'STOP_GRACEFUL', 'STOP_EMERGENCY', 'STOP_HYBRID',
    'OUTCOME_OK', 'OUTCOME_FAILED', 'OUTCOME_DIED', 'OUTCOME_TIMEOUT', 'OUTCOME_BROKEN',
    'LEFTOVER_DISCARD', 'LEFTOVER_WARN',
    'WORKER_STARTED', 'WORKER_DIED', 'WORKER_STOPPED', 'WORKER_DISCARDED', 'WORKER_TASK_STARTED',
    'WORKER_TASK_FINISHED', 'WORKER_ACQUIRED', 'WORKER_RELEASED', 'WORKER_EVENTS', 'WorkerEventPayload',
    'RemoteWorkerError', 'RemoteCallableError', 'RemoteTaskError', 'RemoteWorkerDiedError', 'RemoteTaskTimeoutError',
    'RemoteWorkerBusyError', 'RemoteWorkerStoppedError', 'RemoteWorkerPoolClosedError', 'RemoteProtocolError',
    'RemoteObjectError', 'RemoteLeaseExpiredError',
]
