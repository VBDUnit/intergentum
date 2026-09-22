# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейт канона: межпроцессный этаж с heartbeat (арх 006 §3 «Межпроцессный этаж»; навык §5.6; ТЗ §3 п.13).

Мёртвый держатель (дочерний процесс убит) → живость по pid отвечает «нет», следующий захват проходит;
читатель-зомби `InterprocessReadWriteLock` выметен. Дочерние процессы — `spawn`-контекст: так работает и
на Windows, и на Linux; тела дочерних процессов — функции уровня модуля (иначе не переедут при спавне).
"""
import multiprocessing
import os
import time

from sync.errors import WaitExhaustedError
from sync.interprocess import (FileLock, InterprocessManualResetEvent, InterprocessMutex,
                               InterprocessReadWriteLock, InterprocessSemaphore, pid_alive)
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity

#: Сколько ждать старта дочернего процесса: спавн интерпретатора — секунды на медленном CI, но конечен.
CHILD_DEADLINE = 60.0


def _stay_forever(sanity_seconds):
    """Дочерний процесс живёт, пока его не убьют (или пока не выйдет страховочный дедлайн)."""
    stop_at = time.monotonic() + sanity_seconds
    while time.monotonic() < stop_at:
        time.sleep(0.05)


def _child_holds_mutex(mutex, started):
    mutex.acquire(lambda: True, 0.05)
    started.set()
    _stay_forever(CHILD_DEADLINE)


def _child_holds_read(lock, started):
    lock.acquire_read(lambda: True, 0.05)
    started.set()
    _stay_forever(CHILD_DEADLINE)


def _child_holds_write(lock, started):
    lock.acquire_write(lambda: True, 0.05)
    started.set()
    _stay_forever(CHILD_DEADLINE)


def _child_holds_semaphore(semaphore, started):
    semaphore.acquire(lambda: True, 0.05)
    started.set()
    _stay_forever(CHILD_DEADLINE)


def _child_holds_file_lock(path, started):
    lock = FileLock(path, name='child-file-lock')
    lock.acquire(lambda: True, 0.05)
    started.set()
    _stay_forever(CHILD_DEADLINE)


def _child_signals_event(event):
    event.set()


def _child_dies_in_window(mutex, started):
    """Смерть в окне: намерение записано, семафор ОС взят, слот держателя ещё НЕ записан."""
    with mutex._meta:
        mutex._intent = mutex._intents.claim(os.getpid(), mutex.name)
    mutex._lock.acquire()
    started.set()
    _stay_forever(CHILD_DEADLINE)


def _child_semaphore_dies_in_window(semaphore, started):
    with semaphore._meta:
        semaphore._intent = semaphore._intents.claim(os.getpid(), semaphore.name)
    semaphore._semaphore.acquire()
    started.set()
    _stay_forever(CHILD_DEADLINE)


def _child_dies_holding_meta(mutex, started):
    """Смерть под служебным замком состояния."""
    mutex._meta.__enter__()
    started.set()
    _stay_forever(CHILD_DEADLINE)


class _ChildProcess:
    """Дочерний процесс теста: запуск с ожиданием старта, убийство с ожиданием смерти."""

    def __init__(self, test, target, *args):
        self.context = multiprocessing.get_context('spawn')
        self.process = self.context.Process(target=target, args=args, daemon=True)
        self.test = test

    def start(self, started):
        self.process.start()
        started.wait(deadline_sanity(CHILD_DEADLINE), QUANTUM)
        return self.process.pid

    def kill(self):
        self.process.kill()
        self.process.join(CHILD_DEADLINE)
        self.test.assertFalse(self.process.is_alive())


class InterprocessMutexTest(SyncContractCase):
    def test_dead_holder_is_detected_and_the_next_acquire_passes(self):
        """Дочерний держатель убит → `holder_alive()` = «нет», ожидание с ней — ошибка; захват проходит."""
        context = multiprocessing.get_context('spawn')
        mutex = InterprocessMutex(name='ip-mutex', context=context)
        started = InterprocessManualResetEvent(name='child-started', context=context)
        child = _ChildProcess(self, _child_holds_mutex, mutex, started)
        pid = child.start(started)
        self.assertEqual(mutex.holder_pid(), pid)
        self.assertTrue(mutex.holder_alive())
        self.assertFalse(mutex.try_acquire())
        with self.assertRaises(WaitExhaustedError):
            mutex.acquire(lambda: False, QUANTUM)
        child.kill()
        self.assertFalse(pid_alive(pid))
        self.assertFalse(mutex.holder_alive(), 'heartbeat: pid держателя мёртв')
        with self.assertRaises(WaitExhaustedError) as caught:
            mutex.acquire(lambda: True, QUANTUM)
        self.assertIn(str(pid), str(caught.exception), 'ошибка называет мёртвого держателя')
        mutex.acquire(deadline_sanity(), QUANTUM)
        self.assertEqual(mutex.holder_pid(), os.getpid())
        mutex.release()
        self.assertEqual(mutex.holder_pid(), 0)

    def test_holder_dead_before_heartbeat_is_found_by_intention_slot(self):
        """Ревизия A.1: смерть между захватом семафора ОС и записью держателя видна по слоту намерения."""
        context = multiprocessing.get_context('spawn')
        mutex = InterprocessMutex(name='ip-window', context=context)
        started = InterprocessManualResetEvent(name='child-started', context=context)
        child = _ChildProcess(self, _child_dies_in_window, mutex, started)
        pid = child.start(started)
        self.assertEqual(mutex.holder_pid(), 0, 'держатель не записан — окно')
        self.assertIn(pid, mutex.debug_snapshot()['intent_pids'])
        child.kill()
        with self.assertRaises(WaitExhaustedError) as caught:
            mutex.acquire(lambda: True, QUANTUM)
        self.assertIn('намерения', str(caught.exception))
        mutex.acquire(deadline_sanity(), QUANTUM)
        self.assertEqual(mutex.holder_pid(), os.getpid())
        mutex.release()

    def test_dead_holder_of_the_meta_lock_is_released(self):
        """Служебный замок состояния тоже с pid: умер под ним — следующий отпускает и проходит."""
        context = multiprocessing.get_context('spawn')
        mutex = InterprocessMutex(name='ip-meta', context=context)
        started = InterprocessManualResetEvent(name='child-started', context=context)
        child = _ChildProcess(self, _child_dies_holding_meta, mutex, started)
        pid = child.start(started)
        self.assertEqual(mutex._meta.holder_pid(), pid)
        child.kill()
        mutex.acquire(deadline_sanity(), QUANTUM)
        mutex.release()
        self.assertEqual(mutex._meta.holder_pid(), 0)

    def test_heartbeat_records_holder_pid_and_mark(self):
        """Каждый захват пишет pid держателя и монотонную метку; освобождение — стирает."""
        mutex = InterprocessMutex(name='ip-heartbeat')
        mutex.acquire(deadline_sanity(), QUANTUM)
        snapshot = mutex.debug_snapshot()
        self.assertEqual(snapshot['holder_pid'], os.getpid())
        self.assertGreater(snapshot['holder_mark'], 0.0)
        mutex.release()
        self.assertEqual(mutex.holder_pid(), 0)


class InterprocessSemaphoreTest(SyncContractCase):
    def test_dead_holder_slot_is_swept_and_permit_returned(self):
        """Держатель разрешения умер → его слот выметен, разрешение возвращено, захват проходит."""
        context = multiprocessing.get_context('spawn')
        semaphore = InterprocessSemaphore(1, name='ip-sem', context=context)
        started = InterprocessManualResetEvent(name='child-started', context=context)
        child = _ChildProcess(self, _child_holds_semaphore, semaphore, started)
        pid = child.start(started)
        self.assertIn(pid, semaphore.holder_pids())
        self.assertFalse(semaphore.try_acquire())
        child.kill()
        semaphore.acquire(deadline_sanity(), QUANTUM)
        self.assertEqual(semaphore.holder_pids(), (os.getpid(),))
        semaphore.release()


    def test_permit_holder_dead_before_slot_is_returned_by_intention(self):
        """Ревизия A.1: разрешение, взятое умершим до записи слота, возвращается по слоту намерения."""
        context = multiprocessing.get_context('spawn')
        semaphore = InterprocessSemaphore(1, name='ip-sem-window', context=context)
        started = InterprocessManualResetEvent(name='child-started', context=context)
        child = _ChildProcess(self, _child_semaphore_dies_in_window, semaphore, started)
        child.start(started)
        self.assertEqual(semaphore.holder_pids(), ())
        self.assertFalse(semaphore.try_acquire())
        child.kill()
        semaphore.acquire(deadline_sanity(), QUANTUM)
        self.assertEqual(semaphore.holder_pids(), (os.getpid(),))
        semaphore.release()


class InterprocessReadWriteLockTest(SyncContractCase):
    def test_zombie_reader_is_swept_and_writer_enters(self):
        """Читатель-зомби (убитый дочерний процесс в read-слоте) выметен — писатель входит."""
        context = multiprocessing.get_context('spawn')
        lock = InterprocessReadWriteLock(name='ip-rw', context=context)
        started = InterprocessManualResetEvent(name='child-started', context=context)
        child = _ChildProcess(self, _child_holds_read, lock, started)
        pid = child.start(started)
        self.assertIn(pid, lock.reader_pids())
        self.assertFalse(lock.try_acquire_write())
        child.kill()
        lock.acquire_write(deadline_sanity(), QUANTUM)
        self.assertEqual(lock.reader_pids(), ())
        lock.release_write()

    def test_dead_writer_does_not_hold_the_lock(self):
        """Слот писателя — тоже pid + heartbeat: мёртвый писатель замок не держит.

        Исключительный держатель мёртв → текущий ожидающий получает `DeadHolderError` (защищённое
        состояние под подозрением), замок восстановлен, следующий захват проходит — как у мьютекса.
        """
        context = multiprocessing.get_context('spawn')
        lock = InterprocessReadWriteLock(name='ip-rw-w', context=context)
        started = InterprocessManualResetEvent(name='child-started', context=context)
        child = _ChildProcess(self, _child_holds_write, lock, started)
        pid = child.start(started)
        self.assertEqual(lock.writer_pid(), pid)
        self.assertFalse(lock.try_acquire_read())
        child.kill()
        with self.assertRaises(WaitExhaustedError) as caught:
            lock.acquire_read(lambda: True, QUANTUM)
        self.assertIn(str(pid), str(caught.exception))
        self.assertEqual(lock.writer_pid(), 0)
        lock.acquire_read(deadline_sanity(), QUANTUM)
        lock.release_read()

    def test_writer_preference_within_one_process(self):
        """Предпочтение писателя и запрет upgrade — те же гейты, что у поточного `ReadWriteLock`."""
        from sync.errors import LockUpgradeError
        lock = InterprocessReadWriteLock(name='ip-rw-local')
        lock.acquire_read(deadline_sanity(), QUANTUM)
        with self.assertRaises(LockUpgradeError):
            lock.acquire_write(deadline_sanity(), QUANTUM)
        lock.release_read()
        lock.acquire_write(deadline_sanity(), QUANTUM)
        lock.acquire_write(lambda: False, QUANTUM)
        lock.release_write()
        lock.release_write()


class InterprocessEventTest(SyncContractCase):
    def test_child_sets_event_and_parent_wakes(self):
        """Событие переезжает в дочерний процесс при спавне; `set` там будит `wait` здесь."""
        context = multiprocessing.get_context('spawn')
        event = InterprocessManualResetEvent(name='ip-event', context=context)
        child = _ChildProcess(self, _child_signals_event, event)
        child.process.start()
        event.wait(deadline_sanity(CHILD_DEADLINE), QUANTUM)
        self.assertTrue(event.is_set())
        child.process.join(CHILD_DEADLINE)

    def test_wait_on_event_of_a_dead_owner_is_exhausted(self):
        """Владелец события (кто обязан его взвести) мёртв → ожидание кончается ошибкой, не висит."""
        context = multiprocessing.get_context('spawn')
        event = InterprocessManualResetEvent(name='ip-orphan', context=context)
        started = InterprocessManualResetEvent(name='child-started', context=context)
        mutex = InterprocessMutex(name='dummy', context=context)
        child = _ChildProcess(self, _child_holds_mutex, mutex, started)
        pid = child.start(started)
        event.set_owner(pid)
        child.kill()
        with self.assertRaises(WaitExhaustedError):
            event.wait(lambda: True, QUANTUM)


class FileLockTest(SyncContractCase):
    def test_file_lock_is_released_by_the_os_when_the_holder_dies(self):
        """Файловый замок: держатель убит — ОС отпускает сама, heartbeat не нужен; захват проходит."""
        path = self.out_path('contract-file-lock')
        context = multiprocessing.get_context('spawn')
        started = InterprocessManualResetEvent(name='child-started', context=context)
        child = _ChildProcess(self, _child_holds_file_lock, path, started)
        child.start(started)
        lock = FileLock(path, name='parent-file-lock')
        self.assertFalse(lock.try_acquire())
        with self.assertRaises(WaitExhaustedError):
            lock.acquire(lambda: False, QUANTUM)
        child.kill()
        lock.acquire(deadline_sanity(), QUANTUM)
        lock.release()
