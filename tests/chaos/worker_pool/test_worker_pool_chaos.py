# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11в §4, chaos: воркер умирает посреди ответа; мусор в канале воркера; запуск процессов заблокирован под
нагрузкой — задачи получают честную ошибку, пул жив и работает после снятия блокировки."""
import asyncio

from kernel.acts import ProcessSpawnBlockedError
from kernel.workers import RemoteWorkerError
from tests.contract.kernel.worker_pool import samples
from tests.contract.kernel.worker_pool._support import WorkerAsyncCase, as_module, within


class WorkerPoolChaosTest(WorkerAsyncCase):
    async def test_worker_dies_mid_reply(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1)
        with self.assertRaises(RemoteWorkerError):
            await within(pool.run_async(samples.die_mid_reply))
        self.assertEqual(await within(pool.run_async(samples.add, (1, 2))), 3, 'пул жив, новый воркер')

    async def test_garbage_in_worker_channel(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1)
        with self.assertRaises(RemoteWorkerError):
            await within(pool.run_async(samples.garbage_into_channel))
        self.assertEqual(await within(pool.run_async(samples.add, (2, 2))), 4)

    async def test_spawn_blocked_under_load_then_recovers(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=2, max_free=1)
        with as_module('owner'):
            token = kernel.kernel_block_process_spawn_atomic()
        results = await within(asyncio.gather(*(pool.run_async(samples.add, (i, i)) for i in range(6)),
                                              return_exceptions=True))
        self.assertTrue(all(isinstance(r, ProcessSpawnBlockedError) for r in results), results)
        self.assertEqual(pool.worker_count(), 0, 'неудачные запуски не оставили воркеров')
        with as_module('owner'):
            kernel.kernel_unblock_process_spawn_atomic(token)
        self.assertEqual(await within(pool.run_async(samples.add, (5, 5))), 10)
