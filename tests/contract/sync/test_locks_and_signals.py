# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты канона поточного этажа (арх 006 §3; навык §5.2, §10 п.2–5).

`Semaphore` bounded; `AutoResetEvent.set` будит ровно одного, `ManualResetEvent.set` — всех;
`ReadWriteLock`: писатель ждёт читателей, новые читатели ждут ожидающего писателя, upgrade — ошибка,
реентерабельность без ожидания; `Monitor.pulse` — одного, `pulse_all` — всех, `wait` — по Правилу 3.
"""
from sync.atomic import Atomic
from sync.errors import LockUpgradeError, SemaphoreOverflowError, WaitExhaustedError
from sync.locks import Monitor, ReadWriteLock, Semaphore
from sync.signals import AutoResetEvent, ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity, wait_until

#: Число ожидающих потоков в тестах «будит ровно одного из N»: больше двух, чтобы «один» отличался
#: от «все кроме одного», и мало, чтобы тест оставался миллисекундным.
N_WAITERS = 5


class SemaphoreIsBoundedTest(SyncContractCase):
    def test_release_beyond_initial_count_raises(self):
        """`release` сверх начального счётчика — исключение: баг парности ловится бесплатно."""
        semaphore = Semaphore(2, name='bounded')
        semaphore.acquire(deadline_sanity(), QUANTUM)
        semaphore.release()
        with self.assertRaises(SemaphoreOverflowError):
            semaphore.release()

    def test_acquire_release_pairing_holds(self):
        """Счётчик держит: два захвата проходят, третий не даётся мгновенно, после release — даётся."""
        semaphore = Semaphore(2, name='pair')
        self.assertTrue(semaphore.try_acquire())
        self.assertTrue(semaphore.try_acquire())
        self.assertFalse(semaphore.try_acquire())
        semaphore.release()
        self.assertTrue(semaphore.try_acquire())


class _Waiters:
    """N потоков, ждущих на одном примитиве; считает, сколько прошло."""

    def __init__(self, test, wait):
        self.passed = Atomic(0)
        self.handles = []
        for index in range(N_WAITERS):
            def body(wait=wait):
                wait(deadline_sanity(), QUANTUM)
                self.passed.increment()
            self.handles.append(spawn_thread(body, sanity=deadline_sanity(), name=f'waiter-{index}'))
        self.test = test

    def join_all(self):
        for handle in self.handles:
            handle.result(deadline_sanity(), QUANTUM)


class EventsTest(SyncContractCase):
    def test_auto_reset_event_wakes_exactly_one_waiter(self):
        """`AutoResetEvent.set` будит ровно одного из N и сбрасывается; остальные ждут следующего `set`."""
        event = AutoResetEvent(name='auto')
        waiters = _Waiters(self, event.wait)
        event.set()
        self.assertTrue(wait_until(lambda: waiters.passed.get() == 1))
        # Прошёл ровно один: даже если все N уже ждали, второй не проснётся без второго set.
        self.assertFalse(wait_until(lambda: waiters.passed.get() > 1, seconds=QUANTUM * 10))
        for _ in range(N_WAITERS - 1):
            event.set()
        waiters.join_all()
        self.assertEqual(waiters.passed.get(), N_WAITERS)
        self.assertFalse(event.try_wait(), 'после N пробуждений событие сброшено')

    def test_auto_reset_set_without_waiters_is_remembered_once(self):
        """`set` без ожидающих запоминается; ровно один последующий `wait` проходит без ожидания."""
        event = AutoResetEvent(name='auto-memory')
        event.set()
        event.set()
        self.assertTrue(event.try_wait())
        self.assertFalse(event.try_wait())

    def test_manual_reset_event_wakes_all_waiters(self):
        """`ManualResetEvent.set` будит всех N и остаётся взведённым до `clear`."""
        event = ManualResetEvent(name='manual')
        waiters = _Waiters(self, event.wait)
        event.set()
        waiters.join_all()
        self.assertEqual(waiters.passed.get(), N_WAITERS)
        self.assertTrue(event.is_set())
        event.clear()
        self.assertFalse(event.is_set())
        with self.assertRaises(WaitExhaustedError):
            event.wait(lambda: False, QUANTUM)


class ReadWriteLockTest(SyncContractCase):
    def _reader_holding(self, lock, release):
        started = ManualResetEvent(name='reader-started')

        def body():
            lock.acquire_read(deadline_sanity(), QUANTUM)
            started.set()
            release.wait(deadline_sanity(), QUANTUM)
            lock.release_read()

        handle = spawn_thread(body, sanity=deadline_sanity(), name='reader')
        started.wait(deadline_sanity(), QUANTUM)
        return handle

    def test_writer_waits_for_active_readers(self):
        """Писатель ждёт активных читателей; после их ухода входит."""
        lock = ReadWriteLock(name='rw')
        release = ManualResetEvent(name='release-reader')
        reader = self._reader_holding(lock, release)
        self.assertFalse(lock.try_acquire_write())
        with self.assertRaises(WaitExhaustedError) as caught:
            lock.acquire_write(lambda: False, QUANTUM)
        self.assertIn('reader', str(caught.exception), 'держатель read-замка назван')
        release.set()
        reader.join(deadline_sanity(), QUANTUM)
        lock.acquire_write(deadline_sanity(), QUANTUM)
        lock.release_write()

    def test_new_readers_wait_for_a_waiting_writer(self):
        """Предпочтение писателя: пока писатель ждёт, новые читатели не входят; после писателя — входят."""
        lock = ReadWriteLock(name='rw-pref')
        release_reader = ManualResetEvent(name='release-reader')
        reader = self._reader_holding(lock, release_reader)
        writer_done = ManualResetEvent(name='writer-done')
        release_writer = ManualResetEvent(name='release-writer')

        def writer_body():
            lock.acquire_write(deadline_sanity(), QUANTUM)
            release_writer.wait(deadline_sanity(), QUANTUM)
            lock.release_write()
            writer_done.set()

        writer = spawn_thread(writer_body, sanity=deadline_sanity(), name='writer')
        self.assertTrue(wait_until(lambda: lock.debug_snapshot()['writers_waiting'] == 1))
        self.assertFalse(lock.try_acquire_read(), 'новый читатель не входит при ожидающем писателе')
        release_reader.set()
        reader.join(deadline_sanity(), QUANTUM)
        self.assertTrue(wait_until(lambda: lock.debug_snapshot()['writer'] is not None))
        self.assertFalse(lock.try_acquire_read(), 'читатель не входит при активном писателе')
        release_writer.set()
        writer_done.wait(deadline_sanity(), QUANTUM)
        writer.join(deadline_sanity(), QUANTUM)
        lock.acquire_read(deadline_sanity(), QUANTUM)
        lock.release_read()

    def test_upgrade_read_to_write_is_an_error(self):
        """Держу read, прошу write — `LockUpgradeError` сразу, без ожидания (дедлок-ловушка апгрейда)."""
        lock = ReadWriteLock(name='rw-upgrade')
        lock.acquire_read(deadline_sanity(), QUANTUM)
        try:
            with self.assertRaises(LockUpgradeError):
                lock.acquire_write(deadline_sanity(), QUANTUM)
            with self.assertRaises(LockUpgradeError):
                lock.try_acquire_write()
        finally:
            lock.release_read()

    def test_reentrant_entry_of_the_same_thread_does_not_wait(self):
        """Тот же поток входит повторно без ожидания: read в read, write в write, read внутри write."""
        lock = ReadWriteLock(name='rw-reentrant')
        lock.acquire_write(deadline_sanity(), QUANTUM)
        lock.acquire_write(lambda: False, QUANTUM)
        lock.acquire_read(lambda: False, QUANTUM)
        self.assertTrue(lock.is_write_held_by_current_thread())
        lock.release_read()
        lock.release_write()
        self.assertTrue(lock.is_write_held_by_current_thread())
        lock.release_write()
        self.assertFalse(lock.is_write_held_by_current_thread())
        release = ManualResetEvent(name='release')
        reader = self._reader_holding(lock, release)
        lock.acquire_read(lambda: False, QUANTUM)
        lock.acquire_read(lambda: False, QUANTUM)
        self.assertTrue(lock.is_read_held_by_current_thread())
        lock.release_read()
        lock.release_read()
        release.set()
        reader.join(deadline_sanity(), QUANTUM)

    def test_many_readers_enter_together(self):
        """Читатели не мешают друг другу: N читателей держат замок одновременно."""
        lock = ReadWriteLock(name='rw-many')
        release = ManualResetEvent(name='release')
        readers = [self._reader_holding(lock, release) for _ in range(N_WAITERS)]
        self.assertEqual(lock.debug_snapshot()['readers'], N_WAITERS)
        release.set()
        for handle in readers:
            handle.result(deadline_sanity(), QUANTUM)


class MonitorTest(SyncContractCase):
    def _waiters(self, monitor):
        passed = Atomic(0)
        ready = Atomic(0)
        handles = []
        for index in range(N_WAITERS):
            def body():
                monitor.acquire(deadline_sanity(), QUANTUM)
                ready.increment()
                monitor.wait(deadline_sanity(), QUANTUM)
                monitor.release()
                passed.increment()
            handles.append(spawn_thread(body, sanity=deadline_sanity(), name=f'mon-{index}'))
        # Под замком монитора: все, кто увеличил ready, уже внутри wait (wait отпускает замок атомарно).
        monitor.acquire(deadline_sanity(), QUANTUM)
        while ready.get() < N_WAITERS:
            monitor.release()
            self.assertTrue(wait_until(lambda: ready.get() == N_WAITERS))
            monitor.acquire(deadline_sanity(), QUANTUM)
        return passed, handles

    def test_pulse_wakes_one_and_pulse_all_wakes_all(self):
        """`pulse` будит ровно одного, `pulse_all` — всех остальных."""
        monitor = Monitor(name='mon')
        passed, handles = self._waiters(monitor)
        monitor.pulse()
        monitor.release()
        self.assertTrue(wait_until(lambda: passed.get() == 1))
        self.assertFalse(wait_until(lambda: passed.get() > 1, seconds=QUANTUM * 10))
        monitor.acquire(deadline_sanity(), QUANTUM)
        monitor.pulse_all()
        monitor.release()
        for handle in handles:
            handle.result(deadline_sanity(), QUANTUM)
        self.assertEqual(passed.get(), N_WAITERS)

    def test_wait_follows_rule_3(self):
        """`wait(sanity, quantum)`: без пульса и с `sanity` = «нет» — ошибка ожидания через квант."""
        monitor = Monitor(name='mon-rule3')
        monitor.acquire(deadline_sanity(), QUANTUM)
        try:
            with self.assertRaises(WaitExhaustedError) as caught:
                monitor.wait(lambda: False, QUANTUM)
            self.assertEqual(caught.exception.quanta, 1)
            self.assertTrue(monitor.is_held_by_current_thread(), 'после ошибки замок снова у ждавшего')
        finally:
            monitor.release()

    def test_wait_requires_holding_the_monitor(self):
        """`wait`/`pulse` без удержания замка — ошибка (как `SynchronizationLockException` в C#)."""
        monitor = Monitor(name='mon-unheld')
        with self.assertRaises(RuntimeError):
            monitor.wait(deadline_sanity(), QUANTUM)
        with self.assertRaises(RuntimeError):
            monitor.pulse()

    def test_monitor_is_reentrant(self):
        """Тот же поток входит повторно; `wait` отпускает все уровни и восстанавливает их."""
        monitor = Monitor(name='mon-reentrant')
        monitor.acquire(deadline_sanity(), QUANTUM)
        monitor.acquire(lambda: False, QUANTUM)
        self.assertTrue(monitor.is_held_by_current_thread())
        with self.assertRaises(WaitExhaustedError):
            monitor.wait(lambda: False, QUANTUM)
        self.assertEqual(monitor.debug_snapshot()['depth'], 2)
        monitor.release()
        monitor.release()
        self.assertFalse(monitor.is_held_by_current_thread())
