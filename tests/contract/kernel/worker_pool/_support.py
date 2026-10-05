# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов воркера и пула (ТЗ 1.11в §4).

Ядро — то же, что у тестов транспорта. Воркеры и пулы создаются под идентичностью владельца (`as_module('owner')`):
талоны процесса принадлежат создателю, а задачи можно давать из любого контекста. Уборка — аварийной остановкой,
чтобы упавший тест не оставлял процессов. Каждое ожидание процесса ограничено `CHILD_DEADLINE`.
"""
import asyncio

from kernel.workers import MODE_PROCESS, STOP_EMERGENCY, RemoteWorker, RemoteWorkerPool
from tests.contract.kernel.transport_075._support import TransportAsyncContractCase, TransportContractCase, as_module
from tests.contract.sync._support import DEADLINE

__all__ = ['CHILD_DEADLINE', 'SAMPLES', 'LAZY_TARGET', 'within', 'as_module', 'WorkerAsyncCase', 'WorkerCase']

#: Потолок ожидания одного действия с процессом-воркером (запуск интерпретатора на медленной машине CI — секунды).
CHILD_DEADLINE = DEADLINE * 2
SAMPLES = 'tests.contract.kernel.worker_pool.samples'
LAZY_TARGET = 'tests.contract.kernel.worker_pool.lazy_target'


async def within(coro, seconds=CHILD_DEADLINE):
    return await asyncio.wait_for(coro, seconds)


class _WorkerMixin:
    def make_worker_kernel(self, **overrides):
        return self.make_transport_kernel(**overrides)

    def worker(self, kernel, mode=MODE_PROCESS, name='w', **kwargs):
        with as_module('owner'):
            worker = RemoteWorker(kernel, mode=mode, name=name, **kwargs)
        self.addAsyncCleanup(self._stop_worker, worker)
        return worker

    def pool(self, kernel, name='p', **kwargs):
        with as_module('owner'):
            pool = RemoteWorkerPool(kernel, name=name, **kwargs)
        self.addAsyncCleanup(self._close_pool, pool)
        return pool

    @staticmethod
    async def _stop_worker(worker):
        await within(worker.stop_async(STOP_EMERGENCY))

    @staticmethod
    async def _close_pool(pool):
        await within(pool.close_async(emergency=True))


class WorkerAsyncCase(_WorkerMixin, TransportAsyncContractCase):
    pass


class WorkerCase(TransportContractCase):
    pass
