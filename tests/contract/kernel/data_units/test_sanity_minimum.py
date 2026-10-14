# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`sanity` замков ядра — не константа (ревизия 1.1–1.10, этап 3, F-05; арх 006 §2, вердикт v26.53-gd).

Держатель замка, умерший с захваченным замком, обнаруживается минимальным предикатом «держатели живы»:
ожидающий получает `WaitExhaustedError` не позже одного-двух квантов, а не висит квант за квантом.
"""
import os

from kernel.acts.builtin.block.watchers import PollingWatcher
from kernel.blocks.block import ByteBlock
from kernel.blocks.model import ALWAYS_HOT
from kernel.entities.base import MutableObjectWithSubscribers
from kernel.entities.random import IdentifierRandom
from sync.mutable import MutableObject
from tests._support import world
from tests.contract.sync._support import SyncContractCase, die_holding, expect_exhausted

#: Потоков-прокладок после смерти держателя (см. `die_holding`).
FILLERS = 2


class SanityMinimumTest(SyncContractCase):
    def test_subscribers_lock_detects_dead_holder(self):
        node = MutableObjectWithSubscribers()
        die_holding(self, node._lock().acquire, fillers=FILLERS)
        expect_exhausted(self, lambda: node.subscribe(MutableObject()))

    def test_random_generator_lock_detects_dead_holder(self):
        generator = IdentifierRandom(seed=7, name='test-random')
        die_holding(self, generator._lock.acquire, fillers=FILLERS)
        expect_exhausted(self, generator.next_u64)

    def test_block_lock_detects_dead_holder(self):
        block = ByteBlock('blk', 4, 0, ALWAYS_HOT, b'abcd')
        block._write_lock()                                  # заводит замок блока, не захватывая его
        die_holding(self, block._lock.acquire_write, fillers=FILLERS)
        expect_exhausted(self, lambda: block._mark_corrupted('test'))

    def test_watcher_lock_detects_dead_holder(self):
        watcher = PollingWatcher()
        self.addCleanup(watcher.close)
        die_holding(self, watcher._lock.acquire, fillers=FILLERS)
        path = os.path.join(world.temp_root(), 'fmaos-sanity-minimum-probe')
        expect_exhausted(self, lambda: watcher.add(path))
