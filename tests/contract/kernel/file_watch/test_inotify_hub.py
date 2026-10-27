# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Хаб inotify процесса (`kernel/acts/builtin/watch/watchers/linux.py`) и поток цикла событий: подписку ставят и
снимают и из цикла (такт наблюдателя настроек, закрытие наблюдателей при выгрузке), а поток-читатель хаба разбирает
чтения под тем же замком. Замок хаба держится микросекунды по построению (под ним — только словарь и один системный
вызов; разбор байтов — вне замка), поэтому брать его из цикла законно, как замки коллекций слоя: занятый читателем
замок цикл дожидается, а не падает «нарушением этажа». Слот хаба процесса — без замка: два создателя разом дают один
живой хаб, лишний гаснет сам.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import os
import unittest

from sync.base import holders_alive_sanity
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests._support import world
from tests.contract.sync._support import SyncAsyncContractCase, deadline_sanity

LINUX = world.PLATFORM.startswith('linux')


@unittest.skipUnless(LINUX, 'inotify — путь Linux')
class InotifyHubFloorTest(SyncAsyncContractCase):
    def setUp(self):
        super().setUp()
        from kernel.acts.builtin.watch.watchers import linux
        self.linux = linux
        self.folder = world.make_temp_dir('hub-')
        self.addCleanup(world.remove_tree, self.folder, True)
        self.subscriptions = []
        self.addCleanup(self._unsubscribe)

    def _unsubscribe(self):
        for hub, subscription in self.subscriptions:
            hub.remove(subscription)

    def subscribe(self, name):
        path = os.path.join(self.folder, name)
        world.makedirs(path, exist_ok=True)
        found = self.linux._subscribe(path, self.linux.DIR_MASK, lambda *args: None)
        self.subscriptions.append(found)
        return found

    async def test_loop_waits_out_the_reader_instead_of_a_floor_violation(self):
        hub, _first = self.subscribe('first')
        held, release = ManualResetEvent('hub-held'), ManualResetEvent('hub-release')

        def reader_like():
            with hub._lock.held(holders_alive_sanity(hub._lock)):
                held.set()
                release.wait(deadline_sanity())
        handle = spawn_thread(reader_like, sanity=deadline_sanity(), name='hub-holder')
        held.wait(deadline_sanity())
        spawn_thread(lambda: (world.sleep(0.05), release.set()), sanity=deadline_sanity(), name='hub-release')
        path = os.path.join(self.folder, 'second')
        world.makedirs(path)
        subscription = hub.add(path, self.linux.DIR_MASK, lambda *args: None)    # поток цикла: дождаться, не падать
        self.subscriptions.append((hub, subscription))
        await handle.result_async(deadline_sanity())

    async def test_parallel_creators_get_one_hub(self):
        gate = ManualResetEvent('hub-gate')
        found = []

        def creator(index):
            gate.wait(deadline_sanity())
            found.append(self.subscribe(f'p{index}'))
        handles = [spawn_thread(creator, sanity=deadline_sanity(), name=f'hub-creator-{index}', args=(index,))
                   for index in range(9)]
        gate.set()
        for handle in handles:
            await handle.result_async(deadline_sanity())
        self.assertEqual(len({id(hub) for hub, _ in found}), 1, 'хаб процесса один')
        self.assertEqual(self.linux.hub_count(), 1)
