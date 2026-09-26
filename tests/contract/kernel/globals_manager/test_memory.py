# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.8 §3 п.6: кластер заполнился → следующий; толстая переменная → свой кластер; перерастание слота → переезд с
обновлением каталога, старые читатели дочитывают; политика кусков 2/4 (свободных < 2 → выделить, > 4 → освободить)."""
import threading

from tests.contract.kernel.globals_manager._support import CHILD_DEADLINE, CLUSTER, GlobalsContractCase, act
from tests.contract.sync._support import wait_until


class ClustersTest(GlobalsContractCase):
    def test_full_cluster_spills_into_the_next_one(self):
        kernel = self.make_globals_kernel()
        for i in range(120):                                     # 120 × ~1 КиБ > 64 КиБ
            act(kernel, 'global.var.set', f'v{i}', 'y' * 1000)
        used = {cluster for cluster, _handle in self.snapshot(kernel)['placement'].values()}
        self.assertGreaterEqual(len(used), 2)
        for i in range(120):
            self.assertEqual(act(kernel, 'global.var.get', f'v{i}'), 'y' * 1000)

    def test_fat_variable_gets_its_own_cluster_and_it_is_released_on_delete(self):
        kernel = self.make_globals_kernel()
        act(kernel, 'global.var.set', 'small', 1)
        fat = 'f' * (2 * CLUSTER)
        act(kernel, 'global.var.set', 'fat', fat)
        snapshot = self.snapshot(kernel)
        cluster = snapshot['placement']['fat'][0]
        info = snapshot['clusters'][cluster]
        self.assertTrue(info['fat'])
        self.assertGreaterEqual(info['size'], 2 * CLUSTER)
        self.assertEqual(info['live'], 1, 'толстая — одна в своём кластере')
        self.assertEqual(act(kernel, 'global.var.get', 'fat'), fat)
        act(kernel, 'global.var.delete', 'fat')
        self.assertTrue(wait_until(lambda: cluster not in self.snapshot(kernel)['clusters']
                                   or self.snapshot(kernel)['clusters'][cluster]['state'] != 'active'),
                        'опустевший толстый кластер уходит на снос')

    def test_outgrowing_a_slot_moves_the_variable_and_readers_finish_the_old_value(self):
        kernel = self.make_globals_kernel()
        for i in range(40):
            act(kernel, 'global.var.set', f'filler{i}', 'q' * 1400)      # кластер почти полон
        act(kernel, 'global.var.set', 'grow', 'a')
        before = self.snapshot(kernel)['placement']['grow']
        stop = threading.Event()
        torn = []

        def read():
            while not stop.is_set():
                value = act(kernel, 'global.var.get', 'grow')
                if len(set(value)) != 1:
                    torn.append(value[:10])
        readers = [threading.Thread(target=read) for _ in range(4)]
        for thread in readers:
            thread.start()
        try:
            for size in (100, 5000, 20000, 40000, 3):
                act(kernel, 'global.var.set', 'grow', chr(ord('a') + size % 20) * size)
        finally:
            stop.set()
            for thread in readers:
                thread.join(CHILD_DEADLINE)
        after = self.snapshot(kernel)['placement']['grow']
        self.assertNotEqual(before[0], after[0], 'переменная переехала в другой кластер')
        self.assertEqual(torn, [])
        self.assertEqual(act(kernel, 'global.var.get', 'grow'), chr(ord('a') + 3) * 3)

    def test_piece_policy_two_to_four_free(self):
        kernel = self.make_globals_kernel()
        self.assertTrue(wait_until(lambda: self.snapshot(kernel)['free_clusters'] >= 2), 'с порога свободных ≥ 2')
        for i in range(400):
            act(kernel, 'global.var.set', f'v{i}', 'y' * 1000)
        self.assertTrue(wait_until(lambda: self.snapshot(kernel)['free_clusters'] >= 2), 'расход пополняется')
        for i in range(400):
            act(kernel, 'global.var.delete', f'v{i}')
        self.assertTrue(wait_until(lambda: self.snapshot(kernel)['free_clusters'] <= 4), 'лишние свободные снесены')
        self.assertGreaterEqual(self.snapshot(kernel)['free_clusters'], 2)
