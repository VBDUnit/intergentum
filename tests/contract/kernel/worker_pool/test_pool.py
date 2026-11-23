# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11в §2.6, §4 п.6: пул воркеров — ленивость, потолок всех воркеров, потолок свободных, списание умершего,
умолчания потолков, закрытие штатное и аварийное без оставшихся процессов."""
import asyncio
import os
from types import SimpleNamespace
from unittest.mock import patch

from kernel.acts import names
from kernel.acts.builtin import proc
from tests._support import worker_gates
from tests._support import world
from tests._support.processes import process_alive
from kernel.workers import (MODE_IN_PROCESS, RemoteTaskError, RemoteTaskTimeoutError, RemoteWorkerDiedError,
                            RemoteWorkerPoolClosedError)
from tests.contract.kernel.worker_pool import samples
from tests.contract.kernel.worker_pool._support import WorkerAsyncCase, as_module, within
from tests.contract.sync._support import QUANTUM


class RemoteWorkerPoolTest(WorkerAsyncCase):
    async def test_defaults_follow_cpu_count(self):
        kernel = self.make_worker_kernel()
        with as_module('owner'):
            cpus = kernel.acts.kernel_get_act_atomic(names.CPU_COUNT_ACT_NAME).run().value
        pool = self.pool(kernel)
        self.assertEqual(pool.max_workers, max(2, cpus))
        self.assertEqual(pool.max_free, min(3, cpus))

    async def test_lazy_ceiling_and_reuse(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=2, max_free=1)
        self.assertEqual(pool.worker_count(), 0, 'до первой задачи воркеров нет')
        pids = await within(asyncio.gather(*(pool.run_async(samples.report_pid_slowly, (0.3,)) for _ in range(4))))
        self.assertLessEqual(len(set(pids)), 2, 'не больше потолка воркеров')
        self.assertLessEqual(pool.idle_count(), 1, 'свободных не больше потолка свободных')
        again = await within(pool.run_async(samples.report_pid))
        self.assertIn(again, pids, 'свободный воркер переиспользуется')

    async def test_failed_task_returns_worker_dead_worker_is_discarded(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1)
        first = await within(pool.run_async(samples.report_pid))
        with self.assertRaises(RemoteTaskError):
            await within(pool.run_async(samples.raise_value, ('x',)))
        self.assertEqual(await within(pool.run_async(samples.report_pid)), first, 'исключение задачи — воркер цел')
        with self.assertRaises(RemoteWorkerDiedError):
            await within(pool.run_async(samples.exit_with, (5,)))
        fresh = await within(pool.run_async(samples.report_pid))
        self.assertNotEqual(fresh, first, 'умерший списан, задачу исполняет новый воркер')

    @patch.object(proc, 'os', SimpleNamespace())
    async def test_timeout_replaces_the_worker_without_process_group_support(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1)
        first = await within(pool.run_async(samples.report_pid))
        witness = os.path.join(self.tmp_dir(), 'witness.txt')
        with self.assertRaises(RemoteTaskTimeoutError) as caught:
            await within(pool.run_async(samples.hang_with_witness, (witness,), timeout=QUANTUM * 50))
        self.assertEqual(caught.exception.last_mark, 'witness written')
        self.assertEqual(world.read_text(witness), 'x')
        self.assertFalse(process_alive(first, kernel=kernel, module='owner'))
        self.assertNotEqual(await within(pool.run_async(samples.report_pid)), first)

    async def test_graceful_close_leaves_no_processes(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=2, max_free=2)
        pids = set(await within(asyncio.gather(*(pool.run_async(samples.report_pid_slowly, (0.2,)) for _ in range(2)))))
        await within(pool.close_async())
        for pid in pids:
            self.assertFalse(process_alive(pid, kernel=kernel, module='owner'))
        with self.assertRaises(RemoteWorkerPoolClosedError):
            await pool.run_async(samples.add, (1, 1))

    async def test_emergency_close_kills_busy_workers(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=1, max_free=1)
        pid = await within(pool.run_async(samples.report_pid))
        folder = self.tmp_dir()
        busy = asyncio.ensure_future(pool.run_async(worker_gates.hold, (folder, 'busy')))     # ворота не открываются
        self.assertTrue(await worker_gates.wait_entered_async(folder, 'busy'),
                        'задача дошла до воркера: убивается именно занятый, а не простаивающий')
        await within(pool.close_async(emergency=True))
        self.assertFalse(process_alive(pid, kernel=kernel, module='owner'))
        with self.assertRaises(Exception):
            await within(busy)

    async def test_in_process_pool(self):
        kernel = self.make_worker_kernel()
        pool = self.pool(kernel, max_workers=2, max_free=1, mode=MODE_IN_PROCESS)
        self.assertEqual(await within(pool.run_async(samples.add, (2, 2))), 4)
