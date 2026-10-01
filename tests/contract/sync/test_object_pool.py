# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейт канона: `ObjectPool` (арх 006 §5 «пул объектов»; ТЗ §3 п.8)."""
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict
from sync.errors import FloorViolationError, WaitExhaustedError
from sync.pool import ObjectPool
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.sync._support import QUANTUM, SyncAsyncContractCase, SyncContractCase, deadline_sanity

#: Потоков в гонке на выдаче в contract-слое: 64; стадо в 1000 (ТЗ §3 п.8) — в `tests/soak/sync/` под `--slow`.
N_THREADS = 64

#: Квант ожидания ворот у тысячи потоков: 100 мс, не тестовые 5 мс — физика GIL: тысяча ожидающих,
#: просыпающихся каждые 5 мс, — 200 000 пробуждений в секунду, и главный поток не успевает даже
#: запустить остальных; ворота — «отпустить всех разом», точность кванта здесь не нужна.
GATE_QUANTUM = 0.1


class ObjectPoolTest(SyncContractCase):
    def _pool(self, **kwargs):
        created = Atomic(0)
        destroyed = []

        def factory():
            created.increment()
            return object()

        pool = ObjectPool(factory, destructor=destroyed.append, name='pool', **kwargs)
        return pool, created, destroyed

    def test_free_object_is_handed_out_and_factory_used_only_when_empty(self):
        """Свободный отдаётся повторно; нет свободного — фабрика."""
        pool, created, _ = self._pool(min_idle=0, max_idle=4, hysteresis=0)
        first = pool.acquire(deadline_sanity(), QUANTUM)
        self.assertEqual(created.get(), 1)
        pool.release(first)
        self.assertIs(pool.acquire(deadline_sanity(), QUANTUM), first)
        self.assertEqual(created.get(), 1)
        second = pool.acquire(deadline_sanity(), QUANTUM)
        self.assertIsNot(second, first)
        self.assertEqual(created.get(), 2)

    def test_release_beyond_max_idle_plus_hysteresis_destroys_extras(self):
        """`release` сверх `max_idle` + гистерезис — лишние уничтожаются деструктором до `max_idle`."""
        pool, _, destroyed = self._pool(min_idle=0, max_idle=2, hysteresis=1)
        objects = [pool.acquire(deadline_sanity(), QUANTUM) for _ in range(4)]
        for obj in objects[:3]:
            pool.release(obj)
        self.assertEqual(destroyed, [], 'до max_idle + гистерезис деструктор молчит')
        self.assertEqual(pool.idle_count(), 3)
        pool.release(objects[3])
        self.assertEqual(pool.idle_count(), 2, 'сверх порога — вниз до max_idle')
        self.assertEqual(len(destroyed), 2)

    def test_min_idle_is_topped_up_by_factory(self):
        """Свободных меньше `min_idle` − гистерезис — дозаводятся фабрикой до `min_idle`."""
        pool, created, _ = self._pool(min_idle=3, max_idle=10, hysteresis=1)
        self.assertEqual(pool.idle_count(), 3, 'пул создаётся с min_idle свободных')
        self.assertEqual(created.get(), 3)
        pool.acquire(deadline_sanity(), QUANTUM)
        self.assertEqual(pool.idle_count(), 2, 'в пределах гистерезиса — не дозаводим')
        pool.acquire(deadline_sanity(), QUANTUM)
        self.assertEqual(pool.idle_count(), 3, 'ниже min_idle − гистерезис — дозавели до min_idle')
        self.assertEqual(created.get(), 5)

    def test_max_total_makes_acquire_wait_by_rule_3(self):
        """Ревизия A.2: при потолке `max_total` и всех выданных `acquire` ждёт `release` по Правилу 3."""
        pool, created, _ = self._pool(min_idle=0, max_idle=2, hysteresis=0, max_total=2)
        first = pool.acquire(deadline_sanity(), QUANTUM)
        second = pool.acquire(deadline_sanity(), QUANTUM)
        with self.assertRaises(WaitExhaustedError) as caught:
            pool.acquire(lambda: False, QUANTUM)
        self.assertEqual(caught.exception.quanta, 1)
        self.assertEqual(created.get(), 2, 'фабрика сверх потолка не зовётся')
        waiter = spawn_thread(lambda: pool.acquire(deadline_sanity(), QUANTUM), sanity=deadline_sanity(),
                              name='pool-waiter')
        pool.release(first)
        self.assertIs(waiter.result(deadline_sanity(), QUANTUM), first, 'ждавший получил освобождённый')
        pool.release(second)
        with self.assertRaises(ValueError):
            ObjectPool(object, min_idle=3, max_total=2)

    def test_release_of_a_foreign_object_is_an_error(self):
        """Вернуть в пул чужой объект нельзя — диагностируемая ошибка, не молчаливое принятие."""
        pool, _, _ = self._pool(min_idle=0, max_idle=2, hysteresis=0)
        with self.assertRaises(ValueError):
            pool.release(object())

    def test_many_threads_never_share_an_object(self):
        """Гонка на выдаче: N потоков — ни один объект не выдан двум потокам одновременно."""
        pool, created, _ = self._pool(min_idle=0, max_idle=8, hysteresis=2)
        in_use = ConcurrentDict(name='in-use')
        conflicts = Atomic(0)
        gate = ManualResetEvent(name='gate')

        def body():
            gate.wait(deadline_sanity(), GATE_QUANTUM)
            for _ in range(3):
                obj = pool.acquire(deadline_sanity(), GATE_QUANTUM)     # квант массы — см. GATE_QUANTUM
                if not in_use.try_add(id(obj), True):
                    conflicts.increment()
                in_use.try_remove(id(obj))
                pool.release(obj)

        handles = [spawn_thread(body, sanity=deadline_sanity(), name=f'user-{i}') for i in range(N_THREADS)]
        gate.set()
        outcomes = []
        for handle in handles:
            try:
                handle.result(deadline_sanity(), GATE_QUANTUM)
            except Exception as error:          # диагностика свободно-поточной сборки: собрать ВСЕ исходы
                outcomes.append((handle.name, type(error).__name__, str(error)[:300]))
        if outcomes:
            import traceback
            others = [o for o in outcomes if o[1] != 'WaitExhaustedError']
            first = [(h.name, ''.join(traceback.format_exception(h._error))[-1500:])
                     for h in handles if h._error is not None and type(h._error).__name__ != 'WaitExhaustedError'][:3]
            raise AssertionError(
                f'исходов с ошибкой: {len(outcomes)}, из них не-WaitExhausted: {len(others)} → {others[:5]}; '
                f'трассы: {first}; in-use: {in_use.debug_snapshot()}; пул: {pool.debug_snapshot()}; '
                f'потоков слоя: {len(sync_debug.threads_snapshot())}; первый: {outcomes[0]}')
        self.assertEqual(conflicts.get(), 0)
        self.assertLessEqual(pool.idle_count(), 8 + 2)


class ObjectPoolSanityAndFloorTest(SyncAsyncContractCase):
    """`holders_alive` — минимальный `sanity` пула наружу; `floor_check=False` — пул, который берут и из потока лупа
    (ревизия 1.1–1.10, этап 3: пул наборов посещённых живёт под `KernelLock`)."""

    def _hold_and_die(self, pool):
        held = ManualResetEvent(name='held-and-dying')

        def body():
            pool._lock.acquire(deadline_sanity(), QUANTUM)
            held.set()

        handle = spawn_thread(body, sanity=deadline_sanity(), name='dying-holder')
        held.wait(deadline_sanity(), QUANTUM)
        handle.join(deadline_sanity(), QUANTUM)

    def test_holders_alive_is_a_predicate_that_sees_a_dead_holder(self):
        pool = ObjectPool(object, name='pool', floor_check=False)
        self.assertTrue(callable(pool.holders_alive))
        self.assertTrue(pool.holders_alive())
        self._hold_and_die(pool)
        self.assertFalse(pool.holders_alive())
        with self.assertRaises(WaitExhaustedError):
            pool.acquire(pool.holders_alive, QUANTUM)

    async def test_floor_check_false_lets_the_pool_wait_from_the_loop_thread(self):
        strict = ObjectPool(object, name='strict')
        lenient = ObjectPool(object, name='lenient', floor_check=False)
        self._hold_and_die(strict)
        self._hold_and_die(lenient)
        with self.assertRaises(FloorViolationError):
            strict.acquire(deadline_sanity(), QUANTUM)
        with self.assertRaises(WaitExhaustedError):
            lenient.acquire(lenient.holders_alive, QUANTUM)
