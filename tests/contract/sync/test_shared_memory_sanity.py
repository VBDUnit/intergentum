# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файловый мьютекс диапазона и разделяемый RW-замок: внутренние захваты с минимальным `sanity` «держатель жив»
(вердикт архитектора, ревизия 1.1–1.10, вопрос 9; арх 006 §2). Поток, умерший с захваченным мьютексом
состояния, не превращает `try_acquire_*` соседа в вечное ожидание."""
import os
import secrets
import tempfile
import time

from sync.base import holders_alive_sanity
from sync.errors import WaitExhaustedError
from sync.shared_memory import FileRangeMutex, LockFile, SharedReadWriteLock, SharedRWLockLayout, SharedSegment
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity

LAYOUT = SharedRWLockLayout(readers=4, writers=2)
CEILING = 2.0


def _die_holding(acquire):
    held = ManualResetEvent(name='held-and-dying')

    def body():
        acquire(deadline_sanity(), QUANTUM)
        held.set()

    handle = spawn_thread(body, sanity=deadline_sanity(), name='dying-holder')
    held.wait(deadline_sanity(), QUANTUM)
    handle.join(deadline_sanity(), QUANTUM)


class SharedMemorySanityTest(SyncContractCase):
    def _lock_file(self):
        token = secrets.token_hex(4)
        path = os.path.join(tempfile.gettempdir(), f'fmt{token}.locks')
        lock_file = LockFile.open(path, create=True)
        self.addCleanup(lock_file.unlink)
        return token, lock_file

    def _expect_exhausted(self, action):
        outcome = []

        def body():
            try:
                action()
                outcome.append(None)
            except Exception as error:
                outcome.append(error)

        handle = spawn_thread(body, sanity=deadline_sanity(), name='waiter')
        stop_at = time.monotonic() + CEILING
        while not handle.is_done() and time.monotonic() < stop_at:
            time.sleep(QUANTUM)
        self.assertTrue(handle.is_done(), 'ожидающий завис: sanity внутреннего захвата — константа')
        self.assertIsInstance(outcome[0], WaitExhaustedError, repr(outcome))

    def test_file_range_mutex_sees_dead_holder_thread(self):
        _, lock_file = self._lock_file()
        mutex = FileRangeMutex(lock_file, 5, name='m')
        self.assertTrue(mutex._holders_alive())
        _die_holding(mutex.acquire)
        self.assertFalse(holders_alive_sanity(mutex)())
        self._expect_exhausted(lambda: mutex.acquire(holders_alive_sanity(mutex), QUANTUM))

    def test_shared_rw_lock_internal_sections_do_not_wait_forever(self):
        token, lock_file = self._lock_file()
        segment = SharedSegment.create(f'fmt{token}', LAYOUT.size + 16)
        self.addCleanup(segment.unlink)
        self.addCleanup(segment.close)
        mutex = FileRangeMutex(lock_file, 1, name='state')
        lock = SharedReadWriteLock(segment, 0, mutex, layout=LAYOUT, name='rw')
        lock.initialize()
        _die_holding(mutex.acquire)
        self._expect_exhausted(lock.try_acquire_read)
        self._expect_exhausted(lock.try_acquire_write)
        self._expect_exhausted(lock.sweep_dead)

    def test_no_constant_sanity_left_in_the_layer(self):
        import inspect
        from sync import shared_memory
        self.assertNotIn('lambda: True', inspect.getsource(shared_memory))
