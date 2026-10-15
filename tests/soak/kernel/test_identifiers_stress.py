# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стресс захода 1.2 (ТЗ §1, §3 п.2 и п.4) — стадо потоков, только под `--slow`.

100 000 id из 100 потоков — коллизий нет; стадо потоков × 1000 тиков `notify_change()` — ни один тик не потерян,
родитель насчитал столько же, сколько ребёнок. Объём тиков в медленном слое — 300 потоков (~25 с, под общий потолок
теста 120 с); полные 1000 × 1000 (~240 с) — ночью (`tests/nightly/kernel/test_identifiers_stress_night.py`; вердикт
к отчёту 1.15з, вопрос 5). Упавший тест останавливает своё стадо сигналом, а не бросает его работать под соседями.
"""
from kernel.entities.base import MutableObjectWithSubscribers
from kernel.entities.identifiers import ChunkId
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.kernel.kernel_lock_and_context._support import KernelContractCase
from tests.contract.sync._support import QUANTUM, deadline_sanity

ID_THREADS, ID_PER_THREAD = 100, 1000
#: Медленный слой: 300 потоков × 1000 тиков — замер 1.15з: 24,7 с без нагрузки, запас до потолка теста 120 с.
TICK_THREADS, TICKS = 300, 1000
#: Тики между проверками сигнала остановки: проверка — чтение флага, раз на сотню тиков её цена — шум.
STOP_EVERY = 100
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
    def ticks(self, threads, ticks, deadline):
        """Стадо `threads` потоков по `ticks` тиков; при любом исходе теста стадо останавливается сигналом и
        дожидается — следующий тест процесса стартует без чужих потоков."""
        self._configure_mass()
        child, parent = _Node(), _Node()
        child.subscribe(parent)
        gate = ManualResetEvent(name='gate')
        stop = ManualResetEvent(name='stop')

        def body():
            gate.wait(deadline_sanity(deadline), GATE_QUANTUM)
            for index in range(ticks):
                if index % STOP_EVERY == 0 and stop.is_set():
                    return
                child.notify_change()

        handles = [spawn_thread(body, sanity=deadline_sanity(deadline), name=f'tick-{i}') for i in range(threads)]
        try:
            gate.set()
            for handle in handles:
                handle.result(deadline_sanity(deadline), QUANTUM)
            self.assertEqual(child.change_counter, threads * ticks)
            self.assertEqual(parent.change_counter, threads * ticks)
        finally:
            stop.set()
            gate.set()
            for handle in handles:
                handle.join(deadline_sanity(STRESS_DEADLINE), QUANTUM)

    def test_three_hundred_threads_times_thousand_ticks(self):
        self.ticks(TICK_THREADS, TICKS, STRESS_DEADLINE)
