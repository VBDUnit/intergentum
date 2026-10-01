# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файловый мьютекс диапазона и разделяемый RW-замок: внутренние захваты с минимальным `sanity` «держатель жив»
(вердикт архитектора, ревизия 1.1–1.10, вопрос 9; арх 006 §2). Поток, умерший с захваченным мьютексом
состояния, не превращает `try_acquire_*` соседа в вечное ожидание."""
import os
import secrets
import tempfile

from sync.base import holders_alive_sanity
from sync.os_world import os_world
from sync.shared_memory import FileRangeMutex, LockFile, SharedReadWriteLock, SharedRWLockLayout, SharedSegment
from tests.contract.sync._support import QUANTUM, SyncContractCase, die_holding, expect_exhausted

LAYOUT = SharedRWLockLayout(readers=4, writers=2)
CEILING = 2.0



class SharedMemorySanityTest(SyncContractCase):
    def _lock_file(self):
        token = secrets.token_hex(4)
        path = os.path.join(tempfile.gettempdir(), f'fmt{token}.locks')
        lock_file = LockFile.open(path, create=True)
        self.addCleanup(lock_file.unlink)
        return token, lock_file

    def test_file_range_mutex_sees_dead_holder_thread(self):
        _, lock_file = self._lock_file()
        mutex = FileRangeMutex(lock_file, 5, name='m')
        self.assertTrue(mutex._holders_alive())
        die_holding(self, mutex.acquire)
        self.assertFalse(holders_alive_sanity(mutex)())
        expect_exhausted(self, lambda: mutex.acquire(holders_alive_sanity(mutex), QUANTUM), CEILING)

    def test_shared_rw_lock_internal_sections_do_not_wait_forever(self):
        token, lock_file = self._lock_file()
        segment = SharedSegment.create(f'fmt{token}', LAYOUT.size + 16)
        self.addCleanup(segment.unlink)
        self.addCleanup(segment.close)
        mutex = FileRangeMutex(lock_file, 1, name='state')
        lock = SharedReadWriteLock(segment, 0, mutex, layout=LAYOUT, world=os_world(), name='rw')
        lock.initialize()
        die_holding(self, mutex.acquire)
        expect_exhausted(self, lock.try_acquire_read, CEILING)
        expect_exhausted(self, lock.try_acquire_write, CEILING)
        expect_exhausted(self, lock.sweep_dead, CEILING)
