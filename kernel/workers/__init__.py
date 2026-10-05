# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Универсальный воркер и пул воркеров (заход 1.11в; ТЗ `TZ_phase1_11c_worker_pool.md`, записка
`design_worker_pool.md`): выполнить функцию в отдельном процессе, не зная, что это за функция.

Слой 1 — воркер: `RemoteWorker` (бэкенды `ProcessWorkerBackend` / `InProcessWorkerBackend`), задачи `CallTask` /
`ExitTask` и ответы `TaskResult` / `TaskFailure` — виды структурного слоя, исполнитель `WorkerExecutor` на стороне
воркера без ядра. Слой 2 — пул `RemoteWorkerPool` поверх `sync.AsyncObjectPool`. Что за функции он исполняет, пакет не знает.
"""
from kernel.workers.errors import (RemoteCallableError, RemoteProtocolError, RemoteTaskError, RemoteTaskTimeoutError,
                                   RemoteWorkerBusyError, RemoteWorkerDiedError, RemoteWorkerError,
                                   RemoteWorkerPoolClosedError, RemoteWorkerStoppedError)
from kernel.workers.executor import WorkerExecutor
from kernel.workers.pool import RemoteWorkerPool
from kernel.workers.tasks import CallTask, ExitTask, TaskFailure, TaskResult, WorkerTask
from kernel.workers.worker import (MODE_IN_PROCESS, MODE_PROCESS, OUTCOME_BROKEN, OUTCOME_DIED, OUTCOME_FAILED,
                                   OUTCOME_OK, OUTCOME_TIMEOUT, STOP_EMERGENCY, STOP_GRACEFUL, STOP_HYBRID,
                                   InProcessWorkerBackend, ProcessWorkerBackend, RemoteWorker, TaskOutcome,
                                   WorkerBackend)

__all__ = [
    'RemoteWorker', 'WorkerBackend', 'ProcessWorkerBackend', 'InProcessWorkerBackend', 'TaskOutcome',
    'RemoteWorkerPool', 'WorkerTask', 'CallTask', 'ExitTask', 'TaskResult', 'TaskFailure', 'WorkerExecutor',
    'MODE_PROCESS', 'MODE_IN_PROCESS', 'STOP_GRACEFUL', 'STOP_EMERGENCY', 'STOP_HYBRID',
    'OUTCOME_OK', 'OUTCOME_FAILED', 'OUTCOME_DIED', 'OUTCOME_TIMEOUT', 'OUTCOME_BROKEN',
    'RemoteWorkerError', 'RemoteCallableError', 'RemoteTaskError', 'RemoteWorkerDiedError', 'RemoteTaskTimeoutError',
    'RemoteWorkerBusyError', 'RemoteWorkerStoppedError', 'RemoteWorkerPoolClosedError', 'RemoteProtocolError',
]
