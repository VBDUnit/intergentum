# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейт канона: межпроцессный этаж «по имени» (арх 006 «Межпроцессный этаж»; арх 040 §5.1; ТЗ 1.8 §3 п.8).

Дети системы — отдельные запуски, которые находят общие объекты по имени (арх 030 §4.2, 070 §5), поэтому здесь
всё находится по имени: сегмент разделяемой памяти, файл байтовых замков, RW-замок со списком держателей в
разделяемой памяти. Проверяется канон 040 §5.1: замок — не флаг, а список держателей (pid + heartbeat); убитый
писатель не блокирует следующего; мёртвые читатели выметены; протухший heartbeat при живом pid → мёртвый.
Дочерние процессы — `spawn`, тела — функции уровня модуля.
"""
import multiprocessing
import os
import secrets
import tempfile
import threading
import time

from sync.errors import DeadHolderError, LockUpgradeError, WaitExhaustedError
from sync.shared_memory import (FileRangeMutex, LockFile, SharedReadWriteLock, SharedRWLockLayout,
                                SharedSegment)
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity, wait_until

CHILD_DEADLINE = 60.0
LAYOUT = SharedRWLockLayout(readers=8, writers=4)


def _names():
    token = secrets.token_hex(4)
    return f'fmt{token}', os.path.join(tempfile.gettempdir(), f'fmt{token}.locks')


def _open_lock(segment_name, lock_path, *, clock=None, stale=10.0):
    segment = SharedSegment.attach(segment_name)
    lock_file = LockFile.open(lock_path)
    mutex = FileRangeMutex(lock_file, 1, name='state')
    lock = SharedReadWriteLock(segment.buf, 0, mutex, layout=LAYOUT, name='rw', heartbeat_stale=stale, clock=clock)
    return segment, lock_file, lock


def _stay(seconds):
    stop_at = time.monotonic() + seconds
    while time.monotonic() < stop_at:
        time.sleep(0.02)


def _child_holds_mutex(lock_path, started):
    lock_file = LockFile.open(lock_path)
    FileRangeMutex(lock_file, 3, name='child').acquire(lambda: True, 0.05)
    started.set()
    _stay(CHILD_DEADLINE)


def _child_holds_write(segment_name, lock_path, started):
    _segment, _file, lock = _open_lock(segment_name, lock_path)
    lock.acquire_write(lambda: True, 0.05)
    started.set()
    _stay(CHILD_DEADLINE)


def _child_holds_read_and_dies(segment_name, lock_path, started):
    _segment, _file, lock = _open_lock(segment_name, lock_path)
    lock.acquire_read(lambda: True, 0.05)
    started.set()
    os._exit(0)                      # смерть с read-замком: слот читателя остаётся занятым мертвецом


def _child_reads_value(segment_name, out):
    segment = SharedSegment.attach(segment_name)
    out.put(bytes(segment.buf[LAYOUT.size:LAYOUT.size + 5]))
    segment.close()


class _Child:
    def __init__(self, test, target, *args):
        self.context = multiprocessing.get_context('spawn')
        self.started = self.context.Event()
        self.process = self.context.Process(target=target, args=args + (self.started,), daemon=True)
        self.test = test

    def start(self):
        self.process.start()
        self.test.assertTrue(self.started.wait(CHILD_DEADLINE), 'дочерний процесс не стартовал')
        return self.process.pid

    def kill(self):
        self.process.kill()
        self.process.join(CHILD_DEADLINE)
        self.test.assertFalse(self.process.is_alive())

    def join(self):
        self.process.join(CHILD_DEADLINE)
        self.test.assertFalse(self.process.is_alive())


class _SharedCase(SyncContractCase):
    def make_lock(self, *, clock=None, stale=10.0, extra=16):
        name, path = _names()
        segment = SharedSegment.create(name, LAYOUT.size + extra)
        self.addCleanup(segment.unlink)
        self.addCleanup(segment.close)
        lock_file = LockFile.open(path, create=True)
        self.addCleanup(lock_file.unlink)
        mutex = FileRangeMutex(lock_file, 1, name='state')
        lock = SharedReadWriteLock(segment.buf, 0, mutex, layout=LAYOUT, name='rw', heartbeat_stale=stale,
                                   clock=clock)
        lock.initialize()
        return name, path, segment, lock


class SharedSegmentTest(_SharedCase):
    def test_child_attaches_by_name_and_its_exit_does_not_remove_the_segment(self):
        name, _path, segment, _lock = self.make_lock()
        segment.buf[LAYOUT.size:LAYOUT.size + 5] = b'hello'
        context = multiprocessing.get_context('spawn')
        out = context.Queue()
        child = context.Process(target=_child_reads_value, args=(name, out), daemon=True)
        child.start()
        self.assertEqual(out.get(timeout=CHILD_DEADLINE), b'hello')
        child.join(CHILD_DEADLINE)
        again = SharedSegment.attach(name)
        self.addCleanup(again.close)
        self.assertEqual(bytes(again.buf[LAYOUT.size:LAYOUT.size + 5]), b'hello',
                         'подключившийся процесс вышел — сегмент владельца жив (трекер ресурсов не уносит чужое)')

    def test_create_zeroes_and_attach_to_missing_is_diagnosable(self):
        name, _ = _names()
        segment = SharedSegment.create(name, 4096)
        self.addCleanup(segment.unlink)
        self.addCleanup(segment.close)
        self.assertEqual(bytes(segment.buf[:4096]), b'\x00' * 4096)
        self.assertGreaterEqual(segment.size, 4096)
        with self.assertRaises(FileNotFoundError):
            SharedSegment.attach(name + 'x')


class FileRangeMutexTest(_SharedCase):
    def test_threads_of_one_process_exclude_each_other(self):
        _name, path = _names()
        lock_file = LockFile.open(path, create=True)
        self.addCleanup(lock_file.unlink)
        mutex = FileRangeMutex(lock_file, 7, name='m')
        inside = []
        errors = []

        def worker():
            try:
                for _ in range(200):
                    with mutex.held(deadline_sanity(), QUANTUM):
                        inside.append(1)
                        if len(inside) != 1:
                            errors.append('два потока внутри мьютекса')
                        inside.pop()
            except BaseException as error:           # поток теста: ошибку — в список, ассерт в главном
                errors.append(repr(error))
        threads = [threading.Thread(target=worker) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(CHILD_DEADLINE)
        self.assertEqual(errors, [])

    def test_os_releases_the_range_when_the_holder_process_dies(self):
        _name, path = _names()
        lock_file = LockFile.open(path, create=True)
        self.addCleanup(lock_file.unlink)
        child = _Child(self, _child_holds_mutex, path)
        child.start()
        mutex = FileRangeMutex(lock_file, 3, name='parent')
        self.assertFalse(mutex.try_acquire(), 'диапазон держит дочерний процесс')
        other = FileRangeMutex(lock_file, 4, name='neighbour')
        self.assertTrue(other.try_acquire(), 'соседний байт — независимый замок')
        other.release()
        with self.assertRaises(WaitExhaustedError):
            mutex.acquire(lambda: False, QUANTUM)
        child.kill()
        mutex.acquire(deadline_sanity(), QUANTUM)
        mutex.release()

    def test_release_without_acquire_is_an_error(self):
        _name, path = _names()
        lock_file = LockFile.open(path, create=True)
        self.addCleanup(lock_file.unlink)
        with self.assertRaises(RuntimeError):
            FileRangeMutex(lock_file, 0, name='m').release()


class SharedReadWriteLockTest(_SharedCase):
    def test_readers_share_writer_excludes_and_upgrade_is_refused(self):
        _name, _path, _segment, lock = self.make_lock()
        lock.acquire_read(deadline_sanity(), QUANTUM)
        holding = threading.Event()
        let_go = threading.Event()
        other = []

        def second_reader():
            other.append(lock.try_acquire_read())
            holding.set()
            let_go.wait(CHILD_DEADLINE)
            lock.release_read()                      # отпускает тот поток, который захватил
        thread = threading.Thread(target=second_reader)
        thread.start()
        self.assertTrue(holding.wait(CHILD_DEADLINE))
        self.assertEqual(other, [True], 'второй читатель проходит')
        with self.assertRaises(LockUpgradeError):
            lock.acquire_write(deadline_sanity(), QUANTUM)
        lock.release_read()
        self.assertFalse(lock.try_acquire_write(), 'читатель из другого потока ещё держит')
        let_go.set()
        thread.join(CHILD_DEADLINE)
        lock.acquire_write(deadline_sanity(), QUANTUM)
        self.assertEqual(lock.writer_pid(), os.getpid())
        blocked = []
        thread = threading.Thread(target=lambda: blocked.append(lock.try_acquire_read()))
        thread.start()
        thread.join(CHILD_DEADLINE)
        self.assertEqual(blocked, [False], 'писатель исключает читателей')
        lock.release_write()
        self.assertEqual(lock.writer_pid(), 0)

    def test_writer_preference_new_readers_wait_for_a_waiting_writer(self):
        _name, _path, _segment, lock = self.make_lock()
        lock.acquire_read(deadline_sanity(), QUANTUM)
        writer_done = []
        writer = threading.Thread(target=lambda: (lock.acquire_write(deadline_sanity(), QUANTUM),
                                                  writer_done.append(True), lock.release_write()))
        writer.start()
        self.assertTrue(wait_until(lambda: lock.debug_snapshot()['waiting_writers'] > 0), 'писатель встал в очередь')
        late = []
        reader = threading.Thread(target=lambda: late.append(lock.try_acquire_read()))
        reader.start()
        reader.join(CHILD_DEADLINE)
        self.assertEqual(late, [False], 'предпочтение писателя: новый читатель не проходит мимо ждущего писателя')
        lock.release_read()
        writer.join(CHILD_DEADLINE)
        self.assertEqual(writer_done, [True])

    def test_killed_writer_does_not_block_the_next_one(self):
        name, path, _segment, lock = self.make_lock()
        child = _Child(self, _child_holds_write, name, path)
        pid = child.start()
        self.assertEqual(lock.writer_pid(), pid)
        self.assertFalse(lock.try_acquire_write())
        child.kill()
        with self.assertRaises(DeadHolderError) as caught:
            lock.acquire_write(deadline_sanity(), QUANTUM)
        self.assertIn(str(pid), str(caught.exception), 'ошибка называет мёртвого писателя')
        lock.acquire_write(deadline_sanity(), QUANTUM)
        lock.release_write()

    def test_dead_readers_are_swept(self):
        name, path, _segment, lock = self.make_lock()
        child = _Child(self, _child_holds_read_and_dies, name, path)
        pid = child.start()
        child.join()
        self.assertIn(pid, lock.reader_pids(), 'слот мертвеца занят до выметания')
        lock.acquire_write(deadline_sanity(), QUANTUM)       # выметание — попутно, без ошибки
        self.assertNotIn(pid, lock.reader_pids())
        lock.release_write()

    def test_stale_heartbeat_of_a_live_pid_means_dead(self):
        name, path, _segment, _lock = self.make_lock()
        child = _Child(self, _child_holds_write, name, path)
        pid = child.start()
        self.addCleanup(child.kill)
        # Часы «из будущего»: для этого наблюдателя heartbeat живого держателя протух (дамми-время, без сна).
        _seg, _file, future = _open_lock(name, path, clock=lambda: time.time() + 1000.0, stale=10.0)
        self.addCleanup(_seg.close)
        with self.assertRaises(DeadHolderError) as caught:
            future.acquire_write(deadline_sanity(), QUANTUM)
        self.assertIn(str(pid), str(caught.exception))
        future.acquire_write(deadline_sanity(), QUANTUM)
        epoch = future.write_epoch()
        self.assertTrue(future.still_writer(epoch))
        future.release_write()
        self.assertFalse(future.still_writer(epoch), 'эпоха ограждения: после отпуска писатель больше не владелец')
