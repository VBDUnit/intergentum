# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §1 п.17, п.19: события воркера и пула через менеджер событий ядра, оповещения о них по настройке ядра;
убийство воркера убивает группу процессов целиком."""
import asyncio
import os

from kernel.events import FORM_SYNC
from kernel.notifications import SEVERITY_INFO
from kernel.workers import (STOP_EMERGENCY, WORKER_ACQUIRED, WORKER_DIED, WORKER_DISCARDED, WORKER_EVENTS,
                            WORKER_RELEASED, WORKER_STARTED, WORKER_STOPPED, WORKER_TASK_FINISHED,
                            WORKER_TASK_STARTED, RemoteWorkerDiedError)
from tests.contract.kernel.worker_pool import objects, samples
from tests.contract.kernel.worker_pool._support import WorkerAsyncCase, as_module, within


def _process_gone(pid):
    """Процесс завершён: его нет или он зомби (ждёт уборки родителем)."""
    try:
        with open(f'/proc/{pid}/stat', encoding='ascii') as stat:
            return stat.read().rsplit(')', 1)[1].split()[0] == 'Z'
    except FileNotFoundError:
        return True


class PoolEventsTest(WorkerAsyncCase):
    def record(self, kernel):
        seen = []

        def handler(payload):
            seen.append(payload)

        with as_module('observer'):
            for name in WORKER_EVENTS:
                kernel.events.kernel_subscribe_atomic(name, handler, FORM_SYNC)
        return seen

    async def test_events_of_one_task_in_order(self):
        kernel = self.make_worker_kernel()
        seen = self.record(kernel)
        pool = self.pool(kernel, name='events', max_workers=1, max_free=1)
        await within(pool.run_async(samples.add, (1, 2)))
        names = [payload.event for payload in seen]
        self.assertEqual(names, [WORKER_ACQUIRED, WORKER_STARTED, WORKER_TASK_STARTED, WORKER_TASK_FINISHED,
                                 WORKER_RELEASED])
        self.assertTrue(all(payload.pool == 'events' for payload in seen))
        self.assertEqual(seen[3].status, 'ok')

    async def test_death_and_discard_events(self):
        kernel = self.make_worker_kernel()
        seen = self.record(kernel)
        pool = self.pool(kernel, name='events', max_workers=1, max_free=1)
        with self.assertRaises(RemoteWorkerDiedError):
            await within(pool.run_async(samples.exit_with, (4,)))
        names = [payload.event for payload in seen]
        self.assertIn(WORKER_DIED, names)
        discarded = [payload for payload in seen if payload.event == WORKER_DISCARDED]
        self.assertEqual(len(discarded), 1)
        self.assertEqual(discarded[0].reason, 'died')

    async def test_intentional_stop_event(self):
        kernel = self.make_worker_kernel()
        seen = self.record(kernel)
        worker = self.worker(kernel, name='solo')
        await within(worker.run_async(samples.add, (1, 1)))
        await within(worker.stop_async())
        stopped = [payload for payload in seen if payload.event == WORKER_STOPPED]
        self.assertEqual(len(stopped), 1)
        self.assertIsNone(stopped[0].pool, 'одиночный воркер — без пула')

    async def test_trace_notifications_by_setting(self):
        kernel = self.make_worker_kernel(workers_trace_notifications=True)
        pool = self.pool(kernel, name='traced', max_workers=1, max_free=1)
        await within(pool.run_async(samples.add, (1, 2)))
        codes = [n.code for n in kernel.notifications.ring_snapshot()
                 if n.severity == SEVERITY_INFO and n.code.startswith('workers.')]
        for expected in ('workers.worker_acquired', 'workers.worker_started', 'workers.worker_task_started',
                         'workers.worker_task_finished', 'workers.worker_released'):
            self.assertIn(expected, codes)

    async def test_no_trace_notifications_without_setting(self):
        quiet = self.make_worker_kernel()
        await within(self.pool(quiet, name='quiet', max_workers=1, max_free=1).run_async(samples.add, (1, 2)))
        self.assertFalse([n for n in quiet.notifications.ring_snapshot() if n.code == 'workers.worker_started'],
                         'без настройки оповещений о событиях нет')


class ProcessGroupTest(WorkerAsyncCase):
    async def test_killing_worker_kills_its_grandchildren(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        grandchild = await within(worker.run_async(objects.spawn_grandchild))
        self.assertFalse(_process_gone(grandchild))
        await within(worker.stop_async(STOP_EMERGENCY))
        for _ in range(50):
            if _process_gone(grandchild):
                break
            await asyncio.sleep(0.1)
        self.assertTrue(_process_gone(grandchild), 'внук воркера убит вместе с группой')
        if not _process_gone(grandchild):
            os.kill(grandchild, 9)
