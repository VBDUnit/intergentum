# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты канона `TrackedObject`/`MutableObject`/`MutableObjectWithSubscribers` (арх 005; 085 §2; ТЗ §3 п.4–7)."""
import gc
import tracemalloc

from kernel.entities.base import MutableObjectWithSubscribers, SubscriptionError, TrackedObject
from sync.mutable import MutableObject
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.sync._support import QUANTUM, SyncContractCase, deadline_sanity

#: Гонка инкремента в contract-слое: 32 потока × 1000 тиков; тысяча × тысяча — в `soak` под `--slow`.
N_THREADS = 32
N_TICKS = 1000


class Node(MutableObjectWithSubscribers):
    """Мутабельный узел без полей: только счётчик и подписчики."""

    __slots__ = ()


class TrackedTest(SyncContractCase):
    def test_lineage(self):
        """`TrackedObject` — единый предок; `MutableObject` живёт в `sync/`; контейнеры — ядро."""
        self.assertTrue(issubclass(MutableObject, TrackedObject))
        self.assertTrue(issubclass(MutableObjectWithSubscribers, MutableObject))
        self.assertEqual(MutableObject.__module__, 'sync.mutable')

    def test_notify_change_increments_atomically_under_threads(self):
        """`notify_change()` из N потоков × M тиков — ровно N×M."""
        node = Node()
        gate = ManualResetEvent(name='gate')

        def body():
            gate.wait(deadline_sanity(), QUANTUM)
            for _ in range(N_TICKS):
                node.notify_change()

        handles = [spawn_thread(body, sanity=deadline_sanity(), name=f'tick-{i}') for i in range(N_THREADS)]
        gate.set()
        for handle in handles:
            handle.result(deadline_sanity(), QUANTUM)
        self.assertEqual(node.change_counter, N_THREADS * N_TICKS)


class SubscribersTest(SyncContractCase):
    def test_child_tick_ticks_parent(self):
        """Тик ребёнка → тик родителя (и дальше вверх по контейнерному дереву)."""
        child, parent, root = Node(), Node(), Node()
        child.subscribe(parent)
        parent.subscribe(root)
        child.notify_change()
        self.assertEqual((child.change_counter, parent.change_counter, root.change_counter), (1, 1, 1))
        parent.notify_change()
        self.assertEqual((child.change_counter, parent.change_counter, root.change_counter), (1, 2, 2))

    def test_cycle_does_not_loop(self):
        """Цикл A↔B (не-контейнерная подписка) не зацикливается: набор посещённых."""
        a, b = Node(), Node()
        a.subscribe(b, container=False)
        b.subscribe(a, container=False)
        a.notify_change()
        self.assertEqual((a.change_counter, b.change_counter), (1, 1))

    def test_dead_subscriber_does_not_interfere(self):
        """Слабые ссылки: собранный подписчик не мешает и не удерживается."""
        child = Node()
        parent = Node()
        child.subscribe(parent)
        del parent
        gc.collect()
        child.notify_change()
        self.assertEqual(child.change_counter, 1)
        self.assertEqual(child.subscribers_count(), 0, 'мёртвая ссылка выметена попутно')

    def test_self_subscription_is_an_error(self):
        node = Node()
        with self.assertRaises(SubscriptionError):
            node.subscribe(node)

    def test_second_container_parent_is_an_error(self):
        """Правило дерева (085 §2): контейнерных рёбер у узла ноль или одно; второе — ошибка при `subscribe`."""
        child, first, second = Node(), Node(), Node()
        child.subscribe(first)
        with self.assertRaises(SubscriptionError):
            child.subscribe(second)
        child.subscribe(second, container=False)         # пассажир механизма — можно
        child.unsubscribe(first)
        child.subscribe(second)                          # после снятия контейнер снова один — можно
        self.assertTrue(child.unsubscribe(second))
        self.assertFalse(child.unsubscribe(second))

    def test_notification_carries_no_payload_and_promises_no_order(self):
        """Уведомление — тупой сигнал: у подписчика только вырос счётчик; порядок доставки не обещается."""
        child = Node()
        parents = [Node() for _ in range(4)]
        child.subscribe(parents[0])
        for parent in parents[1:]:
            child.subscribe(parent, container=False)
        child.notify_change()
        self.assertEqual(sorted(p.change_counter for p in parents), [1, 1, 1, 1])

    def test_empty_subscribers_cost_one_increment_and_no_allocation(self):
        """Пустой набор подписчиков — один атомарный инкремент и ни одной аллокации."""
        node = Node()
        node.notify_change()
        gc.collect()
        tracemalloc.start()
        before = tracemalloc.take_snapshot()
        for _ in range(1000):
            node.notify_change()
        after = tracemalloc.take_snapshot()
        tracemalloc.stop()
        growth = sum(stat.size_diff for stat in after.compare_to(before, 'filename') if stat.size_diff > 0)
        self.assertEqual(node.change_counter, 1001)
        #: Порог — 4 КБ: сам `tracemalloc` и снимки шумят на сотни байт; тысяча аллокаций дала бы десятки КБ.
        self.assertLess(growth, 4096, f'аллокации на горячем пути: {growth} байт за 1000 тиков')


class LayerIsolationTest(SyncContractCase):
    def test_kernel_entities_do_not_import_modules_and_sync_does_not_import_kernel(self):
        import ast
        import os
        from tests.base import ROOT
        offences = []
        for area, forbidden in (('kernel/entities', ('modules',)), ('sync', ('kernel', 'modules'))):
            for dirpath, _, files in os.walk(os.path.join(ROOT, area)):
                for name in files:
                    if not name.endswith('.py'):
                        continue
                    path = os.path.join(dirpath, name)
                    with open(path, 'rb') as handle:
                        tree = ast.parse(handle.read(), filename=path)
                    for node in ast.walk(tree):
                        roots = ()
                        if isinstance(node, ast.Import):
                            roots = tuple(alias.name.split('.')[0] for alias in node.names)
                        elif isinstance(node, ast.ImportFrom) and not node.level:
                            roots = ((node.module or '').split('.')[0],)
                        for root in roots:
                            if root in forbidden:
                                offences.append(f'{os.path.relpath(path, ROOT)}: import {root}')
        self.assertEqual(offences, [])
