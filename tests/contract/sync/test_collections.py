# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты канона коллекций слоя (арх 006 §5; арх 005 `MutableObject`; навык §5.4, §10 п.7).

`snapshot()` не меняется после мутаций; `get_or_add` зовёт фабрику ровно раз при гонке N потоков;
`try_update` меняет только при равном comparand; `notify_change()` тикает счётчик на каждую мутацию.
"""
from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict, ConcurrentQueue
from sync.collections_rw import ReadWriteDict, ReadWriteList, ReadWriteQueue, ReadWriteSet
from sync.mutable import MutableObject
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity

#: Потоков в гонке `get_or_add` — по ТЗ §3 п.7 (гонка N потоков); 200 хватает для пересечения.
N_RACERS = 200


class SnapshotTest(SyncContractCase):
    def test_snapshot_is_immutable_and_detached_from_later_mutations(self):
        """`snapshot()` — кортеж на момент; последующие мутации его не меняют."""
        cases = {
            'ReadWriteDict': (ReadWriteDict(name='d'), lambda c: c.set('a', 1), lambda c: c.set('b', 2)),
            'ConcurrentDict': (ConcurrentDict(name='cd'), lambda c: c.set('a', 1), lambda c: c.set('b', 2)),
            'ReadWriteList': (ReadWriteList(name='l'), lambda c: c.append(1), lambda c: c.append(2)),
            'ReadWriteSet': (ReadWriteSet(name='s'), lambda c: c.add(1), lambda c: c.add(2)),
            'ReadWriteQueue': (ReadWriteQueue(name='q'), lambda c: c.enqueue(1), lambda c: c.enqueue(2)),
            'ConcurrentQueue': (ConcurrentQueue(name='cq'), lambda c: c.enqueue(1), lambda c: c.enqueue(2)),
        }
        for name, (collection, first, second) in cases.items():
            with self.subTest(collection=name):
                first(collection)
                snapshot = collection.snapshot()
                self.assertIsInstance(snapshot, tuple)
                second(collection)
                self.assertEqual(len(snapshot), 1)
                self.assertEqual(len(collection.snapshot()), 2)

    def test_live_iteration_does_not_exist(self):
        """Итерации по живой коллекции нет: `for x in collection` — ошибка типа, обход — `snapshot()`."""
        for collection in (ReadWriteDict(name='d'), ReadWriteList(name='l'), ReadWriteSet(name='s'),
                           ReadWriteQueue(name='q'), ConcurrentDict(name='cd'), ConcurrentQueue(name='cq')):
            with self.subTest(collection=type(collection).__name__):
                with self.assertRaises(TypeError):
                    iter(collection)


class CompositeOperationsTest(SyncContractCase):
    def _race_get_or_add(self, collection):
        factory_calls = Atomic(0)
        gate = ManualResetEvent(name='gate')
        results = ConcurrentQueue(name='results')

        def factory():
            factory_calls.increment()
            return object()

        def body():
            gate.wait(deadline_sanity(), QUANTUM)
            results.enqueue(collection.get_or_add('key', factory))

        handles = [spawn_thread(body, sanity=deadline_sanity(), name=f'racer-{i}') for i in range(N_RACERS)]
        gate.set()
        for handle in handles:
            handle.result(deadline_sanity(), QUANTUM)
        self.assertEqual(factory_calls.get(), 1, 'фабрика вызвана ровно раз')
        values = results.snapshot()
        self.assertEqual(len(values), N_RACERS)
        self.assertEqual(len(set(map(id, values))), 1, 'все получили один и тот же объект')

    def test_get_or_add_calls_factory_exactly_once_under_race(self):
        """`get_or_add(key, factory)` при гонке N потоков зовёт фабрику ровно раз — в обоих семействах."""
        self._race_get_or_add(ReadWriteDict(name='rw'))
        self._race_get_or_add(ConcurrentDict(name='c'))

    def test_try_update_changes_only_when_comparand_matches(self):
        """`try_update(key, new, comparand)` меняет только при равенстве текущего значения comparand."""
        for collection in (ReadWriteDict(name='rw'), ConcurrentDict(name='c')):
            with self.subTest(collection=type(collection).__name__):
                collection.set('k', 1)
                self.assertFalse(collection.try_update('k', 5, 2))
                self.assertEqual(collection.try_get('k'), (True, 1))
                self.assertTrue(collection.try_update('k', 5, 1))
                self.assertEqual(collection.try_get('k'), (True, 5))
                self.assertFalse(collection.try_update('absent', 1, None), 'нет ключа — нечего менять')

    def test_try_get_try_remove_add_or_update(self):
        """Составные операции — методами под одним захватом: `try_get`, `try_remove`, `add_or_update`."""
        for collection in (ReadWriteDict(name='rw'), ConcurrentDict(name='c')):
            with self.subTest(collection=type(collection).__name__):
                self.assertEqual(collection.try_get('k'), (False, None))
                self.assertEqual(collection.add_or_update('k', 1, lambda old: old + 10), 1)
                self.assertEqual(collection.add_or_update('k', 1, lambda old: old + 10), 11)
                self.assertEqual(collection.try_remove('k'), (True, 11))
                self.assertEqual(collection.try_remove('k'), (False, None))
                collection.set('a', 1)
                self.assertEqual(collection.keys_snapshot(), ('a',))

    def test_list_composite_operations(self):
        """`ReadWriteList`: `try_pop`, `remove_first_where`, `replace_where` — под одним захватом."""
        items = ReadWriteList(name='l')
        for value in (1, 2, 3, 4):
            items.append(value)
        self.assertEqual(items.try_pop(), (True, 4))
        self.assertEqual(items.remove_first_where(lambda x: x % 2 == 0), (True, 2))
        self.assertEqual(items.remove_first_where(lambda x: x > 100), (False, None))
        self.assertEqual(items.replace_where(lambda x: x == 3, lambda x: 30), 1)
        self.assertEqual(items.snapshot(), (1, 30))
        self.assertEqual(ReadWriteList(name='empty').try_pop(), (False, None))


class ChangeCounterTest(SyncContractCase):
    def test_collections_are_mutable_objects_with_a_change_counter(self):
        """Каждая коллекция — `MutableObject`: `notify_change()` тикает счётчик на каждую мутацию."""
        cases = (
            (ReadWriteDict(name='d'), (lambda c: c.set('a', 1), lambda c: c.try_remove('a'))),
            (ConcurrentDict(name='cd'), (lambda c: c.set('a', 1), lambda c: c.try_remove('a'))),
            (ReadWriteList(name='l'), (lambda c: c.append(1), lambda c: c.try_pop())),
            (ReadWriteSet(name='s'), (lambda c: c.add(1), lambda c: c.try_remove(1))),
            (ReadWriteQueue(name='q'), (lambda c: c.enqueue(1), lambda c: c.try_dequeue())),
            (ConcurrentQueue(name='cq'), (lambda c: c.enqueue(1), lambda c: c.try_dequeue())),
        )
        for collection, mutations in cases:
            with self.subTest(collection=type(collection).__name__):
                self.assertIsInstance(collection, MutableObject)
                before = collection.change_counter
                for index, mutate in enumerate(mutations, start=1):
                    mutate(collection)
                    self.assertEqual(collection.change_counter, before + index)
                collection.snapshot()
                self.assertEqual(collection.change_counter, before + len(mutations), 'чтение не тикает')

    def test_failed_mutation_does_not_tick(self):
        """Мутация, которая ничего не изменила (`try_remove` отсутствующего), счётчик не трогает."""
        collection = ReadWriteDict(name='d')
        before = collection.change_counter
        collection.try_remove('absent')
        self.assertFalse(collection.try_update('absent', 1, 0))
        self.assertEqual(collection.change_counter, before)

    def test_notify_change_is_public_for_batch_edits(self):
        """`notify_change()` публичен: владеющий код зовёт его после пакетной правки."""
        collection = ReadWriteSet(name='s')
        before = collection.change_counter
        collection.notify_change()
        self.assertEqual(collection.change_counter, before + 1)


class BoundedEnqueueTest(SyncContractCase):
    """ТЗ 1.15ж, пакет 2.13 (B-06; вердикт 9.7): «добавить с потолком, вытеснив старейшую» — одним захватом: конкурентные
    добавления при полной очереди дают ровно потолок, выброшено ровно лишнее."""

    def test_concurrent_bounded_enqueue_keeps_the_ceiling_exactly(self):
        from sync.collections_rw import ReadWriteQueue
        from sync.threads import spawn_thread
        queue = ReadWriteQueue('bounded')
        limit, threads, per_thread = 9, 8, 92
        evicted = []

        def push(base):
            for index in range(per_thread):
                accepted, old = queue.enqueue_bounded((base, index), limit, evict_oldest=True)
                self.assertTrue(accepted)
                if old is not None:
                    evicted.append(old)
        handles = [spawn_thread(push, sanity=deadline_sanity(), name=f'bounded-{n}', args=(n,)) for n in range(threads)]
        for handle in handles:
            handle.result(deadline_sanity())
        self.assertEqual(queue.size(), limit)
        self.assertEqual(len(evicted), threads * per_thread - limit, 'выброшено ровно лишнее')

    def test_refuse_new_when_full(self):
        from sync.collections_rw import ReadWriteQueue
        queue = ReadWriteQueue('bounded-refuse')
        self.assertEqual(queue.enqueue_bounded('a', 1, evict_oldest=False), (True, None))
        self.assertEqual(queue.enqueue_bounded('b', 1, evict_oldest=False), (False, None))
        self.assertEqual(queue.enqueue_bounded('c', 1, evict_oldest=True), (True, 'a'))
        self.assertEqual(queue.snapshot(), ('c',))
