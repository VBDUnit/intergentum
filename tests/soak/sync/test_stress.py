# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стресс слоя (ТЗ §4): 1000 потоков одновременно добавляют/удаляют/читают в каждой коллекции и берут каждый
замок — ни одного порванного чтения, счётчики сходятся, нет потерь и дублей. Soak: минуты под нагрузкой —
память не растёт, потоки не текут. Обе сборки Python — матрица CI.

Оснастка тестов читает переменную окружения (вердикт фазы 0: `tests/` — оснастка, не система):
`FMAOS_SOAK_SECONDS` — длительность soak медленного слоя (по умолчанию 90 с — под общий потолок теста 120 с); полный
десятиминутный soak по ТЗ 1.1 — ночью (`tests/nightly/sync/test_soak_night.py`; вердикт к отчёту 1.15з, вопрос 6).
"""
import gc
import threading
import tracemalloc

from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict, ConcurrentQueue
from sync.collections_rw import ReadWriteDict, ReadWriteList, ReadWriteQueue, ReadWriteSet
from sync.locks import Lock, Monitor, ReadWriteLock, RLock, Semaphore
from sync.pool import ObjectPool
from sync.queues import BlockingQueue
from sync.signals import AutoResetEvent, ManualResetEvent
from sync.threads import spawn_thread
from tests._support import world
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity, wait_until

#: По ТЗ §4 — тысяча потоков.
N_THREADS = 1000
#: Операций на поток: достаточно для пересечений, мало для минут.
N_OPS = 20
#: Квант ЛЮБОГО ожидания в теле тысячи потоков (ворота, замки, пул): 5 мс на тысячу ожидающих — шторм
#: пробуждений (200 000 в секунду); канон `006` §2 по вердикту ревизии: при массе ожидающих — десятки-сотни мс.
GATE_QUANTUM = 0.1
#: Дедлайн стресс-теста: 120 с — тысяча потоков на медленном CI под GIL.
STRESS_DEADLINE = 120.0
#: Soak медленного слоя: 90 с — ровная нагрузка заметна, а с прогревом и уборкой тест под потолком раннера 120 с;
#: переопределяется окружением для локальных прогонов. Десять минут по ТЗ 1.1 — ночной слой.
SOAK_SECONDS = float(world.env_get('FMAOS_SOAK_SECONDS', '90'))
#: Допустимый рост памяти за soak: 1 МБ — шум аллокатора и фрагментация, а не утечка на миллионы операций.
SOAK_MEMORY_BUDGET = 1 << 20


def _run_threads(test, body, count=N_THREADS):
    test._configure_mass()
    gate = ManualResetEvent(name='gate')
    handles = [spawn_thread(body, args=(i, gate), sanity=deadline_sanity(STRESS_DEADLINE), name=f'stress-{i}')
               for i in range(count)]
    gate.set()
    for handle in handles:
        handle.result(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)


class CollectionsStressTest(SyncContractCase):
    def test_read_write_dict_under_thousand_threads(self):
        registry = ReadWriteDict(name='stress-dict')
        torn = Atomic(0)

        def body(index, gate):
            gate.wait(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
            for op in range(N_OPS):
                key = (index, op)
                registry.set(key, index)
                found, value = registry.try_get(key)
                if not found or value != index:
                    torn.increment()
                for pair in registry.snapshot():
                    if pair[1] != pair[0][0]:
                        torn.increment()
                        break
                registry.try_remove(key)

        _run_threads(self, body)
        self.assertEqual(torn.get(), 0)
        self.assertEqual(registry.size(), 0)

    def test_concurrent_dict_counters_converge(self):
        counters = ConcurrentDict(name='stress-counters')

        def body(index, gate):
            gate.wait(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
            for _ in range(N_OPS):
                counters.add_or_update(index % 10, 1, lambda old: old + 1)

        _run_threads(self, body)
        self.assertEqual(sum(value for _, value in counters.snapshot()), N_THREADS * N_OPS)

    def test_list_set_queues_no_loss_no_duplicates(self):
        items = ReadWriteList(name='stress-list')
        members = ReadWriteSet(name='stress-set')
        rw_queue = ReadWriteQueue(name='stress-rwq')
        c_queue = ConcurrentQueue(name='stress-cq')
        b_queue = BlockingQueue(name='stress-bq')

        def body(index, gate):
            gate.wait(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
            for op in range(N_OPS):
                token = index * N_OPS + op
                items.append(token)
                members.add(token)
                rw_queue.enqueue(token)
                c_queue.enqueue(token)
                b_queue.enqueue(token)

        _run_threads(self, body)
        expected = N_THREADS * N_OPS
        for collection in (items, members, rw_queue, c_queue, b_queue):
            with self.subTest(collection=type(collection).__name__):
                snapshot = collection.snapshot()
                self.assertEqual(len(snapshot), expected)
                self.assertEqual(len(set(snapshot)), expected)
                self.assertEqual(collection.change_counter, expected)


class LocksStressTest(SyncContractCase):
    def test_every_lock_serialises_a_thousand_threads(self):
        lock = Lock(name='stress-lock')
        rlock = RLock(name='stress-rlock')
        monitor = Monitor(name='stress-monitor')
        rw = ReadWriteLock(name='stress-rw')
        semaphore = Semaphore(3, name='stress-sem')
        shared = {'lock': 0, 'rlock': 0, 'monitor': 0, 'rw': 0, 'sem': 0}
        inside_sem = Atomic(0)
        over = Atomic(0)

        def bump(key):
            value = shared[key]
            shared[key] = value + 1

        def body(index, gate):
            gate.wait(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
            for _ in range(N_OPS):
                with lock.held(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM):
                    bump('lock')
                with rlock.held(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM):
                    with rlock.held(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM):
                        bump('rlock')
                with monitor.held(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM):
                    bump('monitor')
                with rw.write_held(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM):
                    bump('rw')
                with rw.read_held(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM):
                    shared['rw']
                with semaphore.held(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM):
                    if inside_sem.increment() >= 3:
                        over.increment()
                    inside_sem.decrement()

        _run_threads(self, body)
        for key in ('lock', 'rlock', 'monitor', 'rw'):
            self.assertEqual(shared[key], N_THREADS * N_OPS, key)
        self.assertEqual(over.get(), 0)

    def test_auto_reset_event_hands_off_exactly_once_per_set(self):
        event = AutoResetEvent(name='stress-are')
        passed = Atomic(0)

        def body(index, gate):
            gate.wait(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
            event.wait(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
            passed.increment()

        self._configure_mass()
        gate = ManualResetEvent(name='gate')
        handles = [spawn_thread(body, args=(i, gate), sanity=deadline_sanity(STRESS_DEADLINE), name=f'are-{i}')
                   for i in range(N_THREADS)]
        gate.set()
        # `set` без логически ожидающего запоминается один раз, а второй такой `set` — сливается с первым
        # (семантика Win32 AutoResetEvent). Поэтому сигналим только тому, кто уже стоит в `wait`.
        for _ in range(N_THREADS):
            self.assertTrue(wait_until(lambda: event.debug_snapshot()['waiting'] > 0, STRESS_DEADLINE))
            event.set()
        for handle in handles:
            handle.result(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
        self.assertEqual(passed.get(), N_THREADS)
        self.assertFalse(event.try_wait(), 'ровно N сигналов на N ожидающих — лишнего не осталось')

    def test_object_pool_under_thousand_threads(self):
        pool = ObjectPool(object, min_idle=2, max_idle=16, hysteresis=4, name='stress-pool')
        in_use = ConcurrentDict(name='in-use')
        conflicts = Atomic(0)

        def body(index, gate):
            gate.wait(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
            for _ in range(N_OPS):
                obj = pool.acquire(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
                if not in_use.try_add(id(obj), index):
                    conflicts.increment()
                in_use.try_remove(id(obj))
                pool.release(obj)

        _run_threads(self, body)
        self.assertEqual(conflicts.get(), 0)
        self.assertEqual(pool.issued_count(), 0)


class SoakTest(SyncContractCase):
    def test_minutes_under_load_memory_and_threads_are_flat(self):
        """Под нагрузкой SOAK_SECONDS секунд: память не растёт, потоки не текут."""
        self.soak(SOAK_SECONDS)

    def soak(self, seconds):
        """Ровная нагрузка `seconds` секунд: память не растёт, потоки не текут."""
        registry = ReadWriteDict(name='soak-dict')
        counters = ConcurrentDict(name='soak-counters')
        lock = Lock(name='soak-lock')
        pool = ObjectPool(object, min_idle=1, max_idle=4, hysteresis=1, name='soak-pool')
        stop = ManualResetEvent(name='soak-stop')
        operations = Atomic(0)

        def worker(index, gate):
            gate.wait(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
            step = 0
            while not stop.is_set():
                step += 1
                key = (index, step % 8)
                registry.set(key, step)
                registry.try_get(key)
                registry.try_remove(key)
                counters.add_or_update(index % 4, 1, lambda old: old + 1)
                with lock.held(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM):
                    pass
                obj = pool.acquire(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
                pool.release(obj)
                operations.increment()

        #: Потоков в soak — 16: не шторм, а долгая ровная нагрузка; рост памяти виден и на ней.
        gate = ManualResetEvent(name='gate')
        handles = [spawn_thread(worker, args=(i, gate), sanity=deadline_sanity(STRESS_DEADLINE + seconds),
                                name=f'soak-{i}') for i in range(16)]
        threads_before = threading.active_count()
        gate.set()
        # Прогрев: первые секунды — аллокатор и кеши; отсчёт памяти — после.
        warmup_until = world.monotonic() + min(5.0, seconds / 4)
        while world.monotonic() < warmup_until:
            world.sleep(GATE_QUANTUM)
        gc.collect()
        tracemalloc.start()
        baseline, _ = tracemalloc.get_traced_memory()
        stop_at = world.monotonic() + seconds
        while world.monotonic() < stop_at:
            world.sleep(GATE_QUANTUM)
        gc.collect()
        current, _ = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        stop.set()
        for handle in handles:
            handle.result(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
        self.assertGreater(operations.get(), 0)
        self.assertLessEqual(current - baseline, SOAK_MEMORY_BUDGET,
                             f'память выросла на {current - baseline} байт за {seconds} с')
        self.assertLessEqual(threading.active_count(), threads_before + 1, 'потоки текут')
