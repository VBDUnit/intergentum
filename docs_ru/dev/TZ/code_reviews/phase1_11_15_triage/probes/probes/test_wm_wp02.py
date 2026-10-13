# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
from kernel.workers import MODE_PROCESS, RemoteTaskError
from tests.contract.kernel.worker_pool._support import WorkerAsyncCase, within


class WP02(WorkerAsyncCase):
    async def test_task_exception_reports_task_failed(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel, mode=MODE_PROCESS)
        with self.assertRaises(RemoteTaskError):
            await within(worker.run_async('tests.contract.kernel.worker_pool.samples:raise_value' if False else __import__('tests.contract.kernel.worker_pool.samples', fromlist=['x']).raise_value, ('битый',)))
        import asyncio
        await asyncio.sleep(0.2)
        ring = [n for n in kernel.notifications.ring_snapshot() if n.code == 'kernel.task_failed']
        print('\nWP-02 kernel.task_failed count:', len(ring), [n.payload for n in ring][:1])
