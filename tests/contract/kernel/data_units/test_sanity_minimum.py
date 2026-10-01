# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`sanity` замков ядра — не константа (ревизия 1.1–1.10, этап 3, F-05; арх 006 §2, вердикт v26.53-gd).

Держатель замка, умерший с захваченным замком, обнаруживается минимальным предикатом «держатели живы»:
ожидающий получает `WaitExhaustedError` не позже одного-двух квантов, а не висит квант за квантом.
"""
import os
import tempfile
import time

from kernel.acts.builtin.block.watchers import PollingWatcher
from kernel.blocks.block import ByteBlock
from kernel.blocks.model import ALWAYS_HOT
from kernel.entities.base import MutableObjectWithSubscribers
from kernel.entities.random import IdentifierRandom
from sync.errors import WaitExhaustedError
from sync.mutable import MutableObject
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity

#: Потолок ожидания: держатель мёртв, предикат-минимум обязан это заметить за считанные кванты.
CEILING = 1.0


#: Потоков-прокладок после смерти держателя: ОС отдаёт идентификатор мёртвого потока следующему рождённому,
#: и ожидающий с тем же идентификатором выглядел бы для реентерабельного замка его хозяином.
FILLERS = 2


def _die_holding(test, acquire):
    """Захватить замок в чужом потоке и выйти из потока, не отпуская его; занять его идентификатор прокладками."""
    held = ManualResetEvent(name='held-and-dying')

    def body():
        acquire(deadline_sanity(), QUANTUM)
        held.set()

    handle = spawn_thread(body, sanity=deadline_sanity(), name='dying-holder')
    held.wait(deadline_sanity(), QUANTUM)
    handle.join(deadline_sanity(), QUANTUM)
    release = ManualResetEvent(name='release-fillers')
    fillers = [spawn_thread(lambda: release.wait(deadline_sanity(), QUANTUM), sanity=deadline_sanity(),
                            name=f'filler-{i}') for i in range(FILLERS)]
    test.addCleanup(lambda: [f.join(deadline_sanity(), QUANTUM) for f in fillers])
    test.addCleanup(release.set)
    return handle


class SanityMinimumTest(SyncContractCase):
    def _expect_exhausted(self, action):
        """Действие исполняется в своём потоке: при константном `sanity` оно висело бы вечно, а тест обязан упасть."""
        outcome = []

        def body():
            try:
                action()
                outcome.append(None)
            except Exception as error:           # noqa: любая ошибка — в вердикт теста, не в молчание потока
                outcome.append(error)

        handle = spawn_thread(body, sanity=deadline_sanity(), name='waiter')
        deadline = time.monotonic() + CEILING
        while not handle.is_done() and time.monotonic() < deadline:
            time.sleep(QUANTUM)
        self.assertTrue(handle.is_done(), 'ожидающий не получил ошибку за потолок: sanity — константа')
        self.assertIsInstance(outcome[0], WaitExhaustedError, repr(outcome))

    def test_subscribers_lock_detects_dead_holder(self):
        node = MutableObjectWithSubscribers()
        _die_holding(self, node._lock().acquire)
        self._expect_exhausted(lambda: node.subscribe(MutableObject()))

    def test_random_generator_lock_detects_dead_holder(self):
        generator = IdentifierRandom(seed=7, name='test-random')
        _die_holding(self, generator._lock.acquire)
        self._expect_exhausted(generator.next_u64)

    def test_block_lock_detects_dead_holder(self):
        block = ByteBlock('blk', 4, 0, ALWAYS_HOT, b'abcd')
        block._write_lock()                                  # заводит замок блока, не захватывая его
        _die_holding(self, block._lock.acquire_write)
        self._expect_exhausted(lambda: block._mark_corrupted('test'))

    def test_watcher_lock_detects_dead_holder(self):
        watcher = PollingWatcher()
        self.addCleanup(watcher.close)
        _die_holding(self, watcher._lock.acquire)
        path = os.path.join(tempfile.gettempdir(), 'fmaos-sanity-minimum-probe')
        self._expect_exhausted(lambda: watcher.add(path))
