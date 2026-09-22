# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Unit-тесты слоя `sync/`: настройки, `SpinWait`, приведение `Atomic`, очереди, ручки замков, пул потоков."""
import asyncio

from sync import settings as sync_settings
from sync.async_floor import AsyncLock, AsyncQueue
from sync.atomic import coerce_to_int
from sync.base import SpinWait
from sync.collections_rw import ReadWriteList, ReadWriteQueue, ReadWriteSet
from sync.errors import WaitExhaustedError
from sync.locks import Lock, ReadWriteLock, RLock, Semaphore
from sync.queues import BlockingQueue
from sync.signals import ManualResetEvent
from sync.threads import current_thread_wanted, pool_snapshot, run_in_pool, spawn_thread
from tests.contract.sync._support import QUANTUM, SyncAsyncContractCase, SyncContractCase, deadline_sanity


class SettingsTest(SyncContractCase):
    def test_settings_are_validated_and_immutable(self):
        for bad in (dict(spin=-1), dict(quantum=0), dict(debug='loud'), dict(thread_pool_max=0), dict(history=0)):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    sync_settings.SyncSettings(**bad)
        settings = sync_settings.SyncSettings()
        with self.assertRaises(AttributeError):
            settings.spin = 5
        with self.assertRaises(TypeError):
            sync_settings.configure(object())

    def test_configure_returns_previous(self):
        current = sync_settings.current()
        fresh = sync_settings.SyncSettings(debug=sync_settings.DEBUG_OFF)
        self.assertIs(sync_settings.configure(fresh), current)
        self.assertIs(sync_settings.current(), fresh)
        sync_settings.configure(current)


class SpinWaitTest(SyncContractCase):
    def test_ladder_counts_and_resets(self):
        spin = SpinWait()
        for _ in range(SpinWait.SLEEP0_STEPS + 2):
            spin.spin_once()
        self.assertEqual(spin.count, SpinWait.SLEEP0_STEPS + 2)
        self.assertLess(SpinWait.SPIN_STEPS, SpinWait.YIELD_STEPS, 'сначала чистые повторы, потом уступки')
        spin.reset()
        self.assertEqual(spin.count, 0)


class CoercionTest(SyncContractCase):
    def test_coerce_to_int(self):
        self.assertEqual(coerce_to_int(True), 1)
        self.assertEqual(coerce_to_int(-3.99), -3)
        self.assertEqual(coerce_to_int(float('nan')), 0)
        self.assertEqual(coerce_to_int(float('inf')), 0)
        self.assertEqual(coerce_to_int(1 + 2j), 0)
        self.assertEqual(coerce_to_int('5'), 0)


class QueueTest(SyncContractCase):
    def test_blocking_queue_fifo_and_rule_3(self):
        queue = BlockingQueue(name='bq')
        with self.assertRaises(WaitExhaustedError):
            queue.dequeue(lambda: False, QUANTUM)
        queue.enqueue(1)
        queue.enqueue(2)
        self.assertEqual(queue.snapshot(), (1, 2))
        self.assertEqual(queue.size(), 2)
        self.assertEqual(queue.dequeue(deadline_sanity(), QUANTUM), 1)
        self.assertEqual(queue.try_dequeue(), (True, 2))
        self.assertEqual(queue.try_dequeue(), (False, None))

    def test_blocking_queue_wakes_a_waiting_consumer(self):
        queue = BlockingQueue(name='bq-wake')
        consumer = spawn_thread(lambda: queue.dequeue(deadline_sanity(), QUANTUM), sanity=deadline_sanity(),
                                name='consumer')
        queue.enqueue('item')
        self.assertEqual(consumer.result(deadline_sanity(), QUANTUM), 'item')

    def test_read_write_queue_and_set(self):
        queue = ReadWriteQueue(name='rwq')
        self.assertEqual(queue.try_peek(), (False, None))
        queue.enqueue('a')
        self.assertEqual(queue.try_peek(), (True, 'a'))
        self.assertEqual(queue.try_dequeue(), (True, 'a'))
        self.assertEqual(len(queue), 0)
        members = ReadWriteSet(name='rws')
        self.assertTrue(members.add(1))
        self.assertFalse(members.add(1))
        self.assertTrue(members.contains(1))
        self.assertFalse(members.try_remove(2))
        members.clear()
        self.assertEqual(members.snapshot(), ())

    def test_read_write_list_indexing(self):
        items = ReadWriteList(name='rwl')
        items.append('a')
        items.insert(0, 'b')
        self.assertEqual(items.try_get(0), (True, 'b'))
        self.assertEqual(items.try_get(5), (False, None))
        self.assertEqual(items.index_where(lambda x: x == 'a'), 1)
        self.assertTrue(items.try_replace_at(1, 'c'))
        self.assertEqual(items.try_remove_at(0), (True, 'b'))
        self.assertEqual(items.snapshot(), ('c',))


class LockHandlesTest(SyncContractCase):
    def test_held_context_managers_release(self):
        lock = Lock(name='l')
        with lock.held(deadline_sanity(), QUANTUM):
            self.assertTrue(lock.is_held_by_current_thread())
        self.assertFalse(lock.is_held())
        rlock = RLock(name='r')
        with rlock.held(deadline_sanity(), QUANTUM), rlock.held(deadline_sanity(), QUANTUM):
            self.assertEqual(rlock.depth, 2)
        self.assertEqual(rlock.depth, 0)
        rw = ReadWriteLock(name='rw')
        with rw.read_held(deadline_sanity(), QUANTUM):
            self.assertTrue(rw.is_read_held_by_current_thread())
        with rw.write_held(deadline_sanity(), QUANTUM):
            self.assertTrue(rw.is_write_held_by_current_thread())
        semaphore = Semaphore(1, name='s')
        with semaphore.held(deadline_sanity(), QUANTUM):
            self.assertFalse(semaphore.try_acquire())

    def test_release_by_non_owner_is_an_error(self):
        lock = Lock(name='l')
        with self.assertRaises(RuntimeError):
            lock.release()
        rw = ReadWriteLock(name='rw')
        with self.assertRaises(RuntimeError):
            rw.release_read()
        with self.assertRaises(RuntimeError):
            rw.release_write()

    def test_debug_snapshot_names_the_holder_in_verbose(self):
        lock = Lock(name='snap')
        lock.acquire(deadline_sanity(), QUANTUM)
        snapshot = lock.debug_snapshot()
        lock.release()
        self.assertEqual(snapshot['name'], 'snap')
        self.assertIn('MainThread', snapshot['holder'])
        self.assertEqual(len(snapshot['history']), 1)
        self.assertIn('test_sync_units.py', snapshot['history'][0][2])


class ThreadPoolTest(SyncContractCase):
    def test_pool_reuses_workers_and_reports_state(self):
        tasks = [run_in_pool(lambda i=i: i * 2) for i in range(8)]
        self.assertEqual([task.result(deadline_sanity(), QUANTUM) for task in tasks], [i * 2 for i in range(8)])
        snapshot = pool_snapshot()
        self.assertLessEqual(snapshot['workers'], snapshot['max'])
        self.assertGreaterEqual(snapshot['workers'], 1)

    def test_current_thread_wanted_follows_spawn_sanity(self):
        self.assertTrue(current_thread_wanted())
        stop = ManualResetEvent(name='stop')
        handle = spawn_thread(current_thread_wanted, sanity=lambda: not stop.is_set(), name='wanted')
        self.assertTrue(handle.result(deadline_sanity(), QUANTUM))
        stop.set()
        self.assertFalse(handle.wanted())


class AsyncUnitsTest(SyncAsyncContractCase):
    async def test_async_held_and_queue_snapshot(self):
        lock = AsyncLock(name='al')
        async with lock.held(deadline_sanity(), QUANTUM):
            self.assertTrue(lock.is_held_by_current_task())
        self.assertFalse(lock.is_held())
        queue = AsyncQueue(name='aq')
        queue.enqueue(1)
        queue.enqueue(2)
        self.assertEqual(queue.snapshot(), (1, 2))
        self.assertEqual(queue.size(), 2)

    async def test_async_queue_wakes_a_waiting_consumer(self):
        queue = AsyncQueue(name='aq-wake')
        consumer = asyncio.ensure_future(queue.dequeue(deadline_sanity(), QUANTUM))
        await asyncio.sleep(0)
        queue.enqueue('item')
        self.assertEqual(await consumer, 'item')
