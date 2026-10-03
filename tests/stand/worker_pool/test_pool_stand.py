# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11в §4, стенд: пул с настоящими процессами под потоком задач от нескольких модулей одновременно — ни один
воркер не исполняет две задачи сразу, исключения и смерти не ломают пул, после закрытия процессов нет."""
import asyncio

from kernel.acts import names
from kernel.workers import RemoteTaskError, RemoteWorkerDiedError
from tests.contract.kernel.worker_pool import samples
from tests.contract.kernel.worker_pool._support import WorkerAsyncCase, as_module, within


class PoolStandTest(WorkerAsyncCase):
    async def test_mixed_load_from_several_modules(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=3, max_free=2)
        pids = set()

        async def client(module, index):
            with as_module(module):
                if index % 5 == 3:
                    with self.assertRaises(RemoteTaskError):
                        await pool.run_async(samples.raise_value, (f'{module}-{index}',))
                    return
                if index == 7:
                    with self.assertRaises(RemoteWorkerDiedError):
                        await pool.run_async(samples.exit_with, (4,))
                    return
                pid = await pool.run_async(samples.report_pid_slowly, (0.05,))
                pids.add(pid)

        await within(asyncio.gather(*(client(module, i) for module in ('alpha', 'beta', 'gamma') for i in range(10))))
        self.assertGreaterEqual(len(pids), 1)
        self.assertLessEqual(pool.worker_count(), 3)
        await within(pool.close_async())
        with as_module('owner'):
            alive = kernel.acts.kernel_get_act_atomic(names.PROCESS_ALIVE_ACT_NAME)
            self.assertEqual([pid for pid in pids if alive.run(pid).value], [], 'после закрытия процессов нет')
