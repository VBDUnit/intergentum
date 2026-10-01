# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`ConcurrentDict`: Interlocked-операции по ключу и многоключевые мутации — методами коллекции под одним захватом
(вердикт архитектора по F-02 ревизии 1.1–1.10; арх 006 §4 «единая семантика с Meta», §5 «составные операции —
методами коллекции»). Потокобезопасная работа с ключами и значениями — зона ответственности словаря; что значат
ключи и значения — зона того, кто словарь держит."""
import decimal

from sync.atomic import Atomic
from sync.collections_concurrent import ConcurrentDict
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity

N_THREADS = 32
PER_THREAD = 200


def _race(body_factory, count=N_THREADS):
    gate = ManualResetEvent(name='gate')
    handles = [spawn_thread(body_factory(index, gate), sanity=deadline_sanity(), name=f'racer-{index}')
               for index in range(count)]
    gate.set()
    for handle in handles:
        handle.result(deadline_sanity(), QUANTUM)


class InterlockedTest(SyncContractCase):
    def test_add_returns_found_and_previous_and_coerces(self):
        store = ConcurrentDict(name='d')
        self.assertEqual(store.add('n', 5), (False, None))
        self.assertEqual(store.add('n', 2), (True, 5))
        self.assertEqual(store.try_get('n'), (True, 7))
        store.set('f', 2.9)
        self.assertEqual(store.add('f', 1), (True, 2.9))
        self.assertEqual(store.try_get('f'), (True, 3))                   # нецелое усекается, как у Atomic/Meta
        store.set('d', decimal.Decimal('4'))
        self.assertEqual(store.add('d', -1)[1], decimal.Decimal('4'))
        self.assertEqual(store.try_get('d'), (True, 3))

    def test_add_converges_under_race(self):
        store = ConcurrentDict(name='d')

        def factory(index, gate):
            def body():
                gate.wait(deadline_sanity(), QUANTUM)
                for _ in range(PER_THREAD):
                    store.add('counter', 1)
            return body
        _race(factory)
        self.assertEqual(store.try_get('counter'), (True, N_THREADS * PER_THREAD))

    def test_exchange_returns_previous(self):
        store = ConcurrentDict(name='d')
        self.assertEqual(store.exchange('k', 'a'), (False, None))
        self.assertEqual(store.exchange('k', 'b'), (True, 'a'))
        self.assertEqual(store.try_get('k'), (True, 'b'))

    def test_compare_exchange_has_exactly_one_winner(self):
        store = ConcurrentDict(name='d')
        winners = Atomic(0)

        def factory(index, gate):
            def body():
                gate.wait(deadline_sanity(), QUANTUM)
                found, previous = store.compare_exchange('slot', None, index)
                if previous is None:
                    winners.increment()
            return body
        _race(factory)
        self.assertEqual(winners.get(), 1)
        found, value = store.try_get('slot')
        self.assertTrue(found)
        self.assertEqual(store.compare_exchange('slot', value, 'next'), (True, value))
        self.assertEqual(store.compare_exchange('slot', 'stale', 'never'), (True, 'next'))
        self.assertEqual(store.try_get('slot'), (True, 'next'))
        self.assertEqual(store.compare_exchange('absent', 0, 'x'), (False, None), 'отсутствующий равен только None')
        self.assertFalse(store.contains('absent'))

    def test_set_many_is_one_capture(self):
        store = ConcurrentDict(name='d')
        before = store.change_counter
        store.set_many((('a', 1), ('b', 2)))
        self.assertEqual(store.change_counter - before, 1)
        self.assertEqual(sorted(store.snapshot()), [('a', 1), ('b', 2)])
        store.set_many(())
        self.assertEqual(store.change_counter - before, 1)

    def test_update_or_remove(self):
        store = ConcurrentDict(name='d')
        self.assertEqual(store.update_or_remove('k', lambda found, old: (True, (old or 0) + 1)), (False, None))
        self.assertEqual(store.update_or_remove('k', lambda found, old: (True, old + 1)), (True, 1))
        self.assertEqual(store.try_get('k'), (True, 2))
        self.assertEqual(store.update_or_remove('k', lambda found, old: (False, None)), (True, 2))
        self.assertFalse(store.contains('k'))
        self.assertEqual(store.update_or_remove('k', lambda found, old: (False, None)), (False, None))

        def factory(index, gate):
            def body():
                gate.wait(deadline_sanity(), QUANTUM)
                for _ in range(PER_THREAD):
                    store.update_or_remove('c', lambda found, old: (True, (old if found else 0) + 1))
            return body
        _race(factory)
        self.assertEqual(store.try_get('c'), (True, N_THREADS * PER_THREAD))

    def test_update_or_remove_many_is_one_capture_and_all_or_nothing(self):
        """`update_or_remove_many(keys, fn)`: `fn(ключ, найдено, прежнее) → (оставить, новое)` для каждого ключа под
        одним захватом; решения считаются по состоянию до мутации, применяются разом; исключение `fn` — ничего не
        применено; возвращает кортеж `(найдено, прежнее)` по ключам."""
        store = ConcurrentDict('many')
        store.set_many((('a', 1), ('b', 2), ('c', 3)))
        outcome = store.update_or_remove_many(
            ('a', 'b', 'd'), lambda key, found, old: (key != 'b', (old if found else 0) + 10))
        self.assertEqual(outcome, ((True, 1), (True, 2), (False, None)))
        self.assertEqual(dict(store.snapshot()), {'a': 11, 'c': 3, 'd': 10})

        def refuse(key, found, old):
            if key == 'c':
                raise PermissionError('чужое')
            return True, 0
        with self.assertRaises(PermissionError):
            store.update_or_remove_many(('a', 'c'), refuse)
        self.assertEqual(dict(store.snapshot()), {'a': 11, 'c': 3, 'd': 10}, 'отказ — ничего не применено')
        self.assertEqual(store.update_or_remove_many((), lambda key, found, old: (True, 1)), ())
        counter = Atomic(0)

        def bump(key, found, old):
            return True, (old if found else 0) + 1

        def factory(index, gate):
            def body():
                gate.wait(deadline_sanity(), QUANTUM)
                for _ in range(PER_THREAD):
                    store.update_or_remove_many(('x', 'y'), bump)
                    counter.increment()
            return body
        _race(factory)
        self.assertEqual(counter.get(), N_THREADS * PER_THREAD)
        self.assertEqual(dict(store.snapshot())['x'], N_THREADS * PER_THREAD)
        self.assertEqual(dict(store.snapshot())['y'], N_THREADS * PER_THREAD)

    def test_replace_where_removes_by_predicate_and_sets_pairs_in_one_capture(self):
        store = ConcurrentDict(name='d')
        store.set_many((('a/1', 1), ('a/2', 2), ('b/1', 3)))
        before = store.change_counter
        removed = store.replace_where(lambda key, value: key.startswith('a/'), (('a/9', 9), ('b/2', 4)))
        self.assertEqual(sorted(removed), [('a/1', 1), ('a/2', 2)])
        self.assertEqual(sorted(store.snapshot()), [('a/9', 9), ('b/1', 3), ('b/2', 4)])
        self.assertEqual(store.change_counter - before, 1)
        self.assertEqual(store.replace_where(lambda key, value: False, ()), ())
        self.assertEqual(store.change_counter - before, 1)
