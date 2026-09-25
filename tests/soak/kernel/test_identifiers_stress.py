# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стресс захода 1.2 (ТЗ §1, §3 п.2 и п.4) — стадо потоков, только под `--slow`.

100 000 id из 100 потоков — коллизий нет; 1000 потоков × 1000 тиков `notify_change()` = ровно 1 000 000;
подписчики под стадом — родитель насчитал не меньше, чем детей.
"""
from kernel.entities.base import MutableObjectWithSubscribers
from kernel.entities.identifiers import ChunkId
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.kernel.kernel_lock_and_context._support import KernelContractCase
from tests.contract.sync._support import QUANTUM, deadline_sanity

ID_THREADS, ID_PER_THREAD = 100, 1000
TICK_THREADS, TICKS = 1000, 1000
#: Квант массы — см. `_configure_mass`.
GATE_QUANTUM = 0.1
STRESS_DEADLINE = 120.0


class _WithKernel(KernelContractCase):
    """Идентификаторы порождаются только при живом ядре: зерно и время — актами (арх 005)."""

    def setUp(self):
        super().setUp()
        self.make_kernel()


class _Node(MutableObjectWithSubscribers):
    __slots__ = ()


class IdentifierStressTest(_WithKernel):
    def test_hundred_thousand_ids_from_hundred_threads_are_unique(self):
        self._configure_mass()
        gate = ManualResetEvent(name='gate')

        def body():
            gate.wait(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
            return [str(ChunkId.generate()) for _ in range(ID_PER_THREAD)]

        handles = [spawn_thread(body, sanity=deadline_sanity(STRESS_DEADLINE), name=f'id-{i}') for i in range(ID_THREADS)]
        gate.set()
        produced = set()
        total = 0
        for handle in handles:
            chunk = handle.result(deadline_sanity(STRESS_DEADLINE), QUANTUM)
            total += len(chunk)
            produced.update(chunk)
        self.assertEqual(len(produced), total)


class TickStressTest(_WithKernel):
    def test_thousand_threads_times_thousand_ticks(self):
        self._configure_mass()
        child, parent = _Node(), _Node()
        child.subscribe(parent)
        gate = ManualResetEvent(name='gate')

        def body():
            gate.wait(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
            for _ in range(TICKS):
                child.notify_change()

        handles = [spawn_thread(body, sanity=deadline_sanity(STRESS_DEADLINE), name=f'tick-{i}') for i in range(TICK_THREADS)]
        gate.set()
        for handle in handles:
            handle.result(deadline_sanity(STRESS_DEADLINE), QUANTUM)
        self.assertEqual(child.change_counter, TICK_THREADS * TICKS)
        self.assertEqual(parent.change_counter, TICK_THREADS * TICKS)
