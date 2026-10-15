# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты канона: сторож иерархии захвата и граф ожидания (навык §6–§7; арх 006 §6; ТЗ §3 п.10–11)."""
from sync import settings as sync_settings
from sync.errors import DeadlockCycleError, LockHierarchyError
from sync.locks import Lock, RLock
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity

#: Уровни из навыка §6: KernelLock — 0, замки коллекций — 10, Meta — 20.
OUTER_LEVEL = 10
INNER_LEVEL = 20


class HierarchyGuardTest(SyncContractCase):
    def _set_debug(self, mode):
        sync_settings.configure(sync_settings.SyncSettings(debug=mode, quantum=QUANTUM, heavy_quantum=QUANTUM))

    def test_acquiring_a_lower_level_while_holding_a_higher_one_is_an_error_in_minimal(self):
        """Держу внутренний (20), беру внешний (10) — `LockHierarchyError` с именами обоих замков."""
        self._set_debug(sync_settings.DEBUG_MINIMAL)
        outer = Lock(name='outer-collection', level=OUTER_LEVEL)
        inner = RLock(name='inner-meta', level=INNER_LEVEL)
        inner.acquire(deadline_sanity(), QUANTUM)
        try:
            with self.assertRaises(LockHierarchyError) as caught:
                outer.acquire(deadline_sanity(), QUANTUM)
            self.assertIn('outer-collection', str(caught.exception))
            self.assertIn('inner-meta', str(caught.exception))
            self.assertFalse(outer.is_held(), 'замок при отказе не взят')
        finally:
            inner.release()

    def test_correct_order_and_same_level_and_reentry_are_fine(self):
        """Внешний → внутренний, два замка одного уровня, повторный вход — без ошибок."""
        self._set_debug(sync_settings.DEBUG_MINIMAL)
        outer = Lock(name='outer', level=OUTER_LEVEL)
        inner = RLock(name='inner', level=INNER_LEVEL)
        sibling = Lock(name='sibling', level=INNER_LEVEL)
        outer.acquire(deadline_sanity(), QUANTUM)
        inner.acquire(deadline_sanity(), QUANTUM)
        inner.acquire(deadline_sanity(), QUANTUM)
        sibling.acquire(deadline_sanity(), QUANTUM)
        sibling.release()
        inner.release()
        inner.release()
        outer.release()

    def test_hierarchy_is_not_checked_in_off_mode(self):
        """В `off` сторож не работает — цена нулевая: нарушение порядка проходит молча."""
        self._set_debug(sync_settings.DEBUG_OFF)
        outer = Lock(name='outer', level=OUTER_LEVEL)
        inner = Lock(name='inner', level=INNER_LEVEL)
        inner.acquire(deadline_sanity(), QUANTUM)
        outer.acquire(deadline_sanity(), QUANTUM)
        outer.release()
        inner.release()

    def test_verbose_also_guards(self):
        """`verbose` — надмножество `minimal`: сторож иерархии работает и там."""
        outer = Lock(name='outer', level=OUTER_LEVEL)
        inner = Lock(name='inner', level=INNER_LEVEL)
        inner.acquire(deadline_sanity(), QUANTUM)
        try:
            with self.assertRaises(LockHierarchyError):
                outer.acquire(deadline_sanity(), QUANTUM)
        finally:
            inner.release()


class WaitGraphTest(SyncContractCase):
    def test_artificial_cycle_of_two_threads_is_detected_for_both_sides(self):
        """Поток A держит L1 и ждёт L2, поток B держит L2 и ждёт L1 — обе стороны получают ошибку с циклом."""
        first = Lock(name='lock-one', level=OUTER_LEVEL)
        second = Lock(name='lock-two', level=OUTER_LEVEL)
        holding_first = ManualResetEvent(name='holding-first')
        holding_second = ManualResetEvent(name='holding-second')

        def body(mine, theirs, i_hold, they_hold):
            mine.acquire(deadline_sanity(), QUANTUM)
            i_hold.set()
            they_hold.wait(deadline_sanity(), QUANTUM)
            try:
                theirs.acquire(deadline_sanity(), QUANTUM)
                theirs.release()
            finally:
                mine.release()

        a = spawn_thread(body, args=(first, second, holding_first, holding_second),
                         sanity=deadline_sanity(), name='thread-a')
        b = spawn_thread(body, args=(second, first, holding_second, holding_first),
                         sanity=deadline_sanity(), name='thread-b')
        errors = []
        for handle in (a, b):
            with self.assertRaises(DeadlockCycleError) as caught:
                handle.result(deadline_sanity(), QUANTUM)
            errors.append(str(caught.exception))
        for text in errors:
            self.assertIn('lock-one', text)
            self.assertIn('lock-two', text)
            self.assertIn('thread-a', text)
            self.assertIn('thread-b', text)

    def test_self_deadlock_on_non_reentrant_lock_is_detected(self):
        """`Lock` (не реентерабельный) взят дважды одним потоком — цикл длины один, ошибка в `verbose`."""
        lock = Lock(name='self-lock')
        lock.acquire(deadline_sanity(), QUANTUM)
        try:
            with self.assertRaises(DeadlockCycleError):
                lock.acquire(deadline_sanity(), QUANTUM)
        finally:
            lock.release()

    def test_graph_is_not_kept_in_minimal(self):
        """В `minimal` графа нет: тот же цикл двух потоков заканчивается ошибкой ожидания по `sanity`."""
        sync_settings.configure(sync_settings.SyncSettings(
            debug=sync_settings.DEBUG_MINIMAL, quantum=QUANTUM, heavy_quantum=QUANTUM))
        from sync.errors import WaitExhaustedError
        first = Lock(name='m-one', level=OUTER_LEVEL)
        second = Lock(name='m-two', level=OUTER_LEVEL)
        holding_first = ManualResetEvent(name='holding-first')
        holding_second = ManualResetEvent(name='holding-second')

        def body(mine, theirs, i_hold, they_hold):
            mine.acquire(deadline_sanity(), QUANTUM)
            i_hold.set()
            they_hold.wait(deadline_sanity(), QUANTUM)
            calls = []
            try:
                theirs.acquire(lambda: calls.append(1) or len(calls) < 5, QUANTUM)
                theirs.release()
            finally:
                mine.release()

        a = spawn_thread(body, args=(first, second, holding_first, holding_second),
                         sanity=deadline_sanity(), name='thread-a')
        b = spawn_thread(body, args=(second, first, holding_second, holding_first),
                         sanity=deadline_sanity(), name='thread-b')
        outcomes = []
        for handle in (a, b):
            try:
                handle.result(deadline_sanity(), QUANTUM)
                outcomes.append(None)
            except WaitExhaustedError as error:
                outcomes.append(error)
        self.assertTrue(any(isinstance(o, WaitExhaustedError) for o in outcomes),
                        'хотя бы одна сторона исчерпала ожидание по sanity; циклов в minimal никто не ищет')


class WaitGraphGarbageTest(SyncContractCase):
    """Поиск цикла в графе ожидания не оставляет циклического мусора (находка гейта 1.16 на 3.13t).

    Обход был вложенной функцией, рекурсивно зовущей саму себя через замыкание: функция → ячейка → функция — цикл
    ссылок, и с ним путь и множество посещённых. В отладочном режиме `verbose` поиск идёт на каждом ожидании, и каждый
    вызов оставлял мусор, который убирает только циклический сборщик, — когда соберётся. Тест длительной нагрузки слоя
    видел это как рост памяти, зависящий от момента сборки."""

    def test_registering_a_wait_leaves_no_cyclic_garbage(self):
        import gc
        from sync import debug
        lock = Lock(name='graph-garbage')
        gc.collect()
        gc.disable()
        self.addCleanup(gc.enable)
        for _ in range(0x1992):
            debug.graph_register_wait(lock)
            debug.graph_unregister_wait()
        self.assertEqual(gc.collect(), 0, 'поиск цикла оставил недостижимые объекты')
