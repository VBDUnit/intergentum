# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`drain()` у очередей слоя — снимок и очистка одним захватом (ревизия 1.1–1.10, этап 2; арх 006 §5
«составные операции — методами коллекции»)."""
from sync.collections_concurrent import ConcurrentQueue
from sync.collections_rw import ReadWriteQueue
from sync.queues import BlockingQueue
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity

N_WRITERS = 8
PER_WRITER = 200


def _queues():
    return (ConcurrentQueue(name='cq'), ReadWriteQueue(name='rwq'), BlockingQueue(name='bq'))


class DrainTest(SyncContractCase):
    def test_drain_returns_items_in_order_and_empties_the_queue(self):
        for queue in _queues():
            with self.subTest(kind=type(queue).__name__):
                for item in range(5):
                    queue.enqueue(item)
                self.assertEqual(queue.drain(), (0, 1, 2, 3, 4))
                self.assertEqual(queue.size(), 0)
                self.assertEqual(queue.drain(), ())

    def test_drain_ticks_change_counter_once_when_not_empty_and_never_when_empty(self):
        for queue in _queues():
            with self.subTest(kind=type(queue).__name__):
                queue.enqueue(1)
                queue.enqueue(2)
                before = queue.change_counter
                queue.drain()
                self.assertEqual(queue.change_counter - before, 1)
                before = queue.change_counter
                queue.drain()
                self.assertEqual(queue.change_counter - before, 0)

    def test_concurrent_enqueue_during_drain_loses_nothing(self):
        for queue in _queues():
            with self.subTest(kind=type(queue).__name__):
                gate = ManualResetEvent(name='gate')

                def writer(base):
                    def body():
                        gate.wait(deadline_sanity(), QUANTUM)
                        for i in range(PER_WRITER):
                            queue.enqueue(base + i)
                    return body

                handles = [spawn_thread(writer(w * PER_WRITER), sanity=deadline_sanity(), name=f'writer-{w}')
                           for w in range(N_WRITERS)]
                collected = []
                gate.set()
                while any(not h.is_done() for h in handles):
                    collected.extend(queue.drain())
                for handle in handles:
                    handle.result(deadline_sanity(), QUANTUM)
                collected.extend(queue.drain())
                self.assertEqual(sorted(collected), list(range(N_WRITERS * PER_WRITER)))
                self.assertEqual(queue.size(), 0)
