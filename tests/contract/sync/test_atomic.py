# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейт канона: `Atomic` — семантика Interlocked, единая с `Meta` (арх 006 §4; арх 011 §3; навык §5.1)."""
from sync.atomic import Atomic
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity

#: Потоков в гонке инкремента в contract-слое: 64 — достаточно для настоящего пересечения на 4 ядрах;
#: стадо в 1000 потоков (ТЗ §3 п.6) — в `tests/soak/sync/`, под `--slow`: CI и песочница его не гоняют.
N_THREADS = 64
#: Квант ожидания ворот у тысячи потоков: 100 мс, не тестовые 5 мс — физика GIL: тысяча ожидающих,
#: просыпающихся каждые 5 мс, — 200 000 пробуждений в секунду, и главный поток не успевает даже
#: запустить остальных; ворота — «отпустить всех разом», точность кванта здесь не нужна.
GATE_QUANTUM = 0.1
#: Инкрементов на поток: достаточно, чтобы потоки реально пересекались, а не отработали по очереди.
N_PER_THREAD = 50


class AtomicTest(SyncContractCase):
    def test_compare_exchange_returns_previous_and_swaps_only_on_equality(self):
        """`compare_exchange(comparand, value)` → предыдущее; замена только при равенстве."""
        atomic = Atomic(5)
        self.assertEqual(atomic.compare_exchange(4, 9), 5)
        self.assertEqual(atomic.get(), 5)
        self.assertEqual(atomic.compare_exchange(5, 9), 5)
        self.assertEqual(atomic.get(), 9)

    def test_exchange_and_set_return_previous(self):
        """`exchange` возвращает предыдущее значение любого типа; `set`/`get` — базовые."""
        atomic = Atomic('a')
        self.assertEqual(atomic.exchange(('b',)), 'a')
        self.assertEqual(atomic.get(), ('b',))
        atomic.set(None)
        self.assertIsNone(atomic.get())

    def test_increment_converges_under_many_threads(self):
        """`increment` под N потоков сходится ровно к N×M — ни один инкремент не потерян."""
        atomic = Atomic(0)
        gate = ManualResetEvent(name='gate')

        def body():
            gate.wait(deadline_sanity(), GATE_QUANTUM)
            for _ in range(N_PER_THREAD):
                atomic.increment()

        handles = [spawn_thread(body, sanity=deadline_sanity(), name=f'inc-{i}') for i in range(N_THREADS)]
        gate.set()
        for handle in handles:
            handle.result(deadline_sanity(), QUANTUM)
        self.assertEqual(atomic.get(), N_THREADS * N_PER_THREAD)

    def test_increment_decrement_add_return_previous(self):
        """Числовые операции возвращают предыдущее значение (протокол «кто первый»)."""
        atomic = Atomic(10)
        self.assertEqual(atomic.increment(), 10)
        self.assertEqual(atomic.decrement(), 11)
        self.assertEqual(atomic.add(5), 10)
        self.assertEqual(atomic.get(), 15)

    def test_non_number_is_zero_and_fraction_is_truncated(self):
        """Приведение как у `Meta`: не-число (строка, `None`, объект) — 0; нецелое — усекается."""
        for value in ('abc', '', None, object()):
            with self.subTest(value=value):
                atomic = Atomic(value)
                self.assertIs(atomic.increment(), value, 'предыдущее возвращается как было')
                self.assertEqual(atomic.get(), 1)
        atomic = Atomic(2.9)
        self.assertEqual(atomic.increment(), 2.9)
        self.assertEqual(atomic.get(), 3)
        atomic = Atomic(-2.9)
        self.assertEqual(atomic.add(1), -2.9)
        self.assertEqual(atomic.get(), -1, 'усечение — отсечение дробной части, не округление вниз')
        atomic = Atomic(1)
        self.assertEqual(atomic.add('7'), 1)
        self.assertEqual(atomic.get(), 1, 'нечисловое слагаемое — ноль')
        self.assertEqual(atomic.add(2.5), 1)
        self.assertEqual(atomic.get(), 3, 'дробное слагаемое усекается')
