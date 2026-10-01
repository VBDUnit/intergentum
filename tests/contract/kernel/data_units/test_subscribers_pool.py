# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пул наборов посещённых у `MutableObjectWithSubscribers` — `sync.ObjectPool` слоя (ревизия 1.1–1.10,
этап 3, F-01; арх 006 §5 «пул объектов»; навык `sync-primitives` §5.4)."""
from kernel.entities import base
from kernel.entities.base import VISITED_POOL_SIZE, MutableObjectWithSubscribers
from sync.pool import ObjectPool
from tests.contract.kernel.data_units._support import UnitsContractCase

NOTIFICATIONS = 10_000
DEPTH = 4


class SubscribersPoolTest(UnitsContractCase):
    def test_visited_pool_is_the_layer_object_pool(self):
        self.assertIsInstance(base._visited_pool, ObjectPool)
        self.assertEqual(base._visited_pool.debug_snapshot()['max_idle'], VISITED_POOL_SIZE)

    def test_visited_sets_are_reused_across_notifications(self):
        chain = [MutableObjectWithSubscribers() for _ in range(DEPTH)]
        for child, parent in zip(chain, chain[1:]):
            child.subscribe(parent)
        created_before = base._visited_pool.debug_snapshot()['created']
        for _ in range(NOTIFICATIONS):
            chain[0].notify_change()
        created = base._visited_pool.debug_snapshot()['created'] - created_before
        self.assertLessEqual(created, VISITED_POOL_SIZE + DEPTH)
        self.assertEqual(chain[-1].change_counter, NOTIFICATIONS)
        self.assertEqual(base._visited_pool.issued_count(), 0, 'каждый набор возвращён в пул')
