# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`ReadWriteLock` под конкуренцией будит не всех ждущих, а тех, кто может войти (находка гейта 1.16 на 3.13t).

Одно условие на всех и `notify_all` на каждом отпускании будили всё стадо ждущих, хотя войти мог один писатель. Под
GIL проснувшиеся всё равно шли по очереди и почти не стоили; на свободно-поточной сборке они действительно толкаются
на ядрах: замер гейта — 60 пробуждений на одну операцию при 100 писателях, стресс коллекций слоя (1000 потоков)
не укладывался в потолок теста. Свойство «отпускание будит того, кто может войти» — здесь: писатели ждут на своём
условии, отпускание записи будит одного писателя, если писатели ждут, иначе всех читателей; последний отпустивший
читатель будит одного писателя.

Пробуждения считаются подменой `threading.Condition.wait` на время теста — это опора наблюдения, не образец."""
import threading

from sync.collections_rw import ReadWriteList
from sync.locks import ReadWriteLock
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from sync.errors import WaitExhaustedError
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity, wait_until

#: Писателей одновременно и операций каждого: стадо заметно уже на десятках ждущих (замер: 44 пробуждения на операцию
#: при 50 писателях).
WRITERS, OPS = 50, 40
#: Потолок пробуждений на операцию: одно — вошедший, плюс доля ожиданий, истёкших по кванту, и спин-попытки.
WAKEUPS_PER_OP = 5


class _CountedWaits:
    """Подмена `threading.Condition.wait` со счётчиком возвратов (каждый возврат — одно пробуждение ждущего)."""

    def __init__(self, test):
        self.count = 0
        self._guard = threading.Lock()
        original = threading.Condition.wait

        def counted(condition, timeout=None):
            result = original(condition, timeout)
            with self._guard:
                self.count += 1
            return result

        threading.Condition.wait = counted
        test.addCleanup(setattr, threading.Condition, 'wait', original)


class RwLockWakeupsTest(SyncContractCase):
    def _hammer(self, body):
        start = ManualResetEvent(name='hammer-start')

        def run():
            start.wait(deadline_sanity(60.0), QUANTUM)
            body()

        handles = [spawn_thread(run, sanity=deadline_sanity(60.0), name=f'hammer-{index}') for index in range(WRITERS)]
        start.set()
        for handle in handles:
            handle.join(deadline_sanity(60.0), QUANTUM)

    def test_contended_writers_do_not_wake_the_whole_herd(self):
        items = ReadWriteList(name='herd-list')
        waits = _CountedWaits(self)

        def body():
            for op in range(OPS):
                items.append(op)

        self._hammer(body)
        operations = WRITERS * OPS
        self.assertEqual(len(items.snapshot()), operations)
        self.assertLessEqual(waits.count / operations, WAKEUPS_PER_OP,
                             f'пробуждений на операцию {waits.count / operations:.1f}: отпускание будит всё стадо')

    def test_readers_and_writers_mixed_keep_writer_preference_and_finish(self):
        lock = ReadWriteLock(name='mixed-rw')
        shared = {'value': 0}
        seen = []

        def body():
            for op in range(OPS):
                if op % 4 == 0:
                    with lock.write_held(deadline_sanity(60.0), QUANTUM):
                        shared['value'] += 1
                else:
                    with lock.read_held(deadline_sanity(60.0), QUANTUM):
                        seen.append(shared['value'])

        self._hammer(body)
        self.assertEqual(shared['value'], WRITERS * OPS // 4)
        self.assertEqual(len(seen), WRITERS * OPS - WRITERS * OPS // 4)
        self.assertTrue(lock.try_acquire_write(), 'после всех — замок свободен')
        lock.release_write()


class RwLockPhaseFairTest(SyncContractCase):
    """Фазовый порядок (вердикт архитектора к находке гейта 1.16): читатели, ждавшие во время записи, входят все разом
    сразу за ней — даже если за это время пришёл писатель; новые читатели при ждущем писателе ждут его (предпочтение
    писателя: поток читателей не морит писателя голодом); писатель ждёт, пока выйдет впущенная фаза читателей."""

    def _thread(self, body, name):
        return spawn_thread(body, sanity=deadline_sanity(30.0), name=name)

    def test_readers_waiting_through_a_write_enter_before_the_next_writer(self):
        lock = ReadWriteLock(name='phase-rw')
        lock.acquire_write(deadline_sanity(), QUANTUM)
        reader_in, release_reader = ManualResetEvent(name='reader-in'), ManualResetEvent(name='release-reader')
        writer_in, release_writer = ManualResetEvent(name='writer-in'), ManualResetEvent(name='release-writer')

        def reader():
            with lock.read_held(deadline_sanity(30.0), QUANTUM):
                reader_in.set()
                release_reader.wait(deadline_sanity(30.0), QUANTUM)

        def writer():
            with lock.write_held(deadline_sanity(30.0), QUANTUM):
                writer_in.set()
                release_writer.wait(deadline_sanity(30.0), QUANTUM)

        handles = [self._thread(reader, 'phase-reader')]
        self.assertTrue(wait_until(lambda: lock.debug_snapshot()['readers_waiting'] == 1), 'читатель не встал ждать')
        handles.append(self._thread(writer, 'phase-writer'))
        self.assertTrue(wait_until(lambda: lock.debug_snapshot()['writers_waiting'] == 1), 'писатель не встал ждать')
        lock.release_write()
        self.assertTrue(wait_until(reader_in.is_set), 'читатель, ждавший запись, не вошёл раньше следующего писателя')
        self.assertFalse(writer_in.is_set(), 'писатель вошёл при впущенном читателе')
        self.assertFalse(lock.try_acquire_read(), 'новый читатель обогнал ждущего писателя')
        release_reader.set()
        self.assertTrue(wait_until(writer_in.is_set), 'писатель не вошёл после фазы читателей')
        release_writer.set()
        for handle in handles:
            handle.join(deadline_sanity(), QUANTUM)
        self.assertTrue(lock.try_acquire_read())
        lock.release_read()

    def test_a_reader_that_gave_up_leaves_no_ghost_in_front_of_the_writer(self):
        lock = ReadWriteLock(name='ghost-rw')
        lock.acquire_write(deadline_sanity(), QUANTUM)
        give_up = ManualResetEvent(name='give-up')
        outcome = []

        def reader():
            try:
                lock.acquire_read(lambda: not give_up.is_set(), QUANTUM)
                outcome.append('entered')
                lock.release_read()
            except WaitExhaustedError:
                outcome.append('gave up')

        handle = self._thread(reader, 'ghost-reader')
        self.assertTrue(wait_until(lambda: lock.debug_snapshot()['readers_waiting'] == 1))
        give_up.set()
        handle.join(deadline_sanity(), QUANTUM)
        self.assertEqual(outcome, ['gave up'])
        self.assertEqual(lock.debug_snapshot()['readers_waiting'], 0, 'бросивший ожидание читатель остался в очереди')
        lock.release_write()
        self.assertTrue(lock.try_acquire_write(), 'писателя держит призрак бросившего читателя')
        lock.release_write()

    def test_mixed_readers_and_writers_do_not_wake_the_herd(self):
        lock = ReadWriteLock(name='mixed-herd')
        waits = _CountedWaits(self)
        start = ManualResetEvent(name='mixed-start')

        def body():
            start.wait(deadline_sanity(60.0), QUANTUM)
            for op in range(OPS):
                if op % 2:
                    with lock.write_held(deadline_sanity(60.0), QUANTUM):
                        pass
                else:
                    with lock.read_held(deadline_sanity(60.0), QUANTUM):
                        pass

        handles = [self._thread(body, f'mixed-{index}') for index in range(WRITERS)]
        start.set()
        for handle in handles:
            handle.join(deadline_sanity(60.0), QUANTUM)
        operations = WRITERS * OPS
        self.assertLessEqual(waits.count / operations, WAKEUPS_PER_OP,
                             f'пробуждений на операцию {waits.count / operations:.1f}: стадо читателей')
