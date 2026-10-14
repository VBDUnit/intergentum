# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 1.10 (WP-01): инвариант арх 045 §3 «хост-постметод — всегда, ровно один раз». Отказ до начала
задачи (плохие аргументы, остановленный воркер) — тоже исход с `post`: пул получает воркер обратно, счётчики сходятся,
закрытие пула не висит; отмена во время очистки аренды — воркер списан, закрытие не висит; `task_timeout` пула
проверяется в конструкторе."""
import asyncio

from kernel.workers import RemoteWorkerStoppedError, STOP_EMERGENCY
from tests._support import worker_gates
from tests.contract.kernel.worker_pool import objects, samples
from tests.contract.kernel.worker_pool._support import WorkerAsyncCase, within


class PostAlwaysTest(WorkerAsyncCase):
    async def test_a_bad_argument_does_not_take_the_worker_away(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1)
        self.assertEqual(await within(pool.run_async(samples.add, (1, 1))), 2)
        with self.assertRaises(ValueError):
            await pool.run_async(samples.add, (1, 1), timeout=-1)
        self.assertEqual((pool.worker_count(), pool.idle_count()), (1, 1), 'отказ до задачи — воркер возвращён')
        self.assertEqual(await within(pool.run_async(samples.add, (2, 2))), 4, 'следующая задача не ждёт вечно')
        with self.assertRaises(TypeError):
            await pool.run_async(1992)                                          # не вызываемое — отказ укладки
        self.assertEqual((pool.worker_count(), pool.idle_count()), (1, 1))
        await within(pool.close_async(timeout=1.0))

    async def test_a_stopped_worker_reports_the_outcome_once_and_is_discarded(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        self.assertEqual(await within(worker.run_async(samples.add, (1, 1))), 2)
        await within(worker.stop_async(STOP_EMERGENCY))
        outcomes = []
        with self.assertRaises(RemoteWorkerStoppedError):
            await worker.run_async(samples.add, (1, 1), post=outcomes.append)
        self.assertEqual([o.worker_usable for o in outcomes], [False], 'исход «сломан» — ровно один раз')
        self.assertIsInstance(outcomes[0].error, RemoteWorkerStoppedError)

    async def test_cancellation_during_lease_cleanup_discards_the_worker_and_the_pool_closes(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1, leftover_policy='warn')
        scope = pool.lease_async()
        lease = await within(scope.__aenter__())
        folder = self.tmp_dir()
        await within(lease.create_async(objects.SlowToDelete, (folder,)))   # остаток: очистка аренды будет долгой
        closing = asyncio.ensure_future(scope.__aexit__(None, None, None))
        self.assertTrue(await worker_gates.wait_entered_async(folder, 'cleanup'),
                        'очистка дошла до удаления остатка и держится на воротах: отмена придёт строго посреди неё')
        closing.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await closing
        self.assertEqual(pool.worker_count(), 0, 'отмена посреди очистки — воркер списан, не завис в выданных')
        await within(pool.close_async())
        self.assert_no_warnings(kernel, allowed=('workers.lease_leftovers',))

    async def test_task_timeout_is_validated_in_the_constructor(self):
        kernel = self.make_worker_kernel()
        for bad in (0, -1, True):
            with self.assertRaises(ValueError):
                self.pool(kernel, task_timeout=bad)
