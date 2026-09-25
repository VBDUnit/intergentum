# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Unit-тесты менеджера блоков: чистая политика такта, модель, настройки, наблюдатели (замысел автора)."""
import os
import shutil
import tempfile
import zlib

from kernel.acts.builtin.block import watchers
from kernel.blocks import policy
from kernel.blocks.block import Slot
from kernel.blocks.model import NOT_IN_RAM, FixedStorage, FullBody, Header
from kernel.blocks.errors import BlockStateError
from kernel.settings import KernelSettings
from tests.base import FmaosTestCase
from tests.contract.sync._support import wait_until


class _FakeBlock:
    def __init__(self, key, size, header_len, category='changing'):
        self._key = key
        self._size = size
        self._header_len = header_len
        self._category = category
        self._file = None
        from sync.atomic import Atomic
        self._reads = Atomic(0)


def _slot(key, size=1000, header=64, presence=0, idle=None):
    slot = Slot(_FakeBlock(key, size, header), 0, lambda s, r: None)
    slot.presence = presence
    slot.popcount = bin(presence & policy.RECENT_MASK).count('1')
    slot.idle = policy.trailing_zeros(presence) if idle is None else idle
    return slot


class PolicyTest(FmaosTestCase):
    def test_age_turns_reads_into_one_presence_bit(self):
        slot = _slot(1)
        self.assertEqual(policy.age(slot, 1000), 1000)
        self.assertEqual((slot.presence, slot.popcount, slot.idle), (1, 1, 0))
        self.assertEqual(policy.age(slot, 1000), 0)
        self.assertEqual((slot.presence, slot.popcount, slot.idle), (2, 1, 1))
        policy.age(slot, 1001)
        self.assertEqual((slot.presence, slot.popcount, slot.idle), (5, 2, 0))
        self.assertTrue(policy.is_proven(slot))

    def test_history_is_bounded(self):
        slot = _slot(1)
        for i in range(policy.HISTORY_TICKS + 10):
            policy.age(slot, i + 1)
        self.assertEqual(slot.presence, policy.HISTORY_MASK)
        self.assertEqual(slot.popcount, policy.RECENT_TICKS)
        self.assertEqual(policy.trailing_zeros(0), policy.HISTORY_TICKS)

    def test_thresholds_take_minimum_of_percent_and_absolute(self):
        settings = KernelSettings(block_swap_start_percent=50, block_swap_start_bytes=1000,
                                  block_swap_target_percent=50, block_swap_target_bytes=10_000,
                                  block_swap_hysteresis_percent=10, block_swap_hysteresis_bytes=5000)
        self.assertEqual(policy.thresholds(4000, settings), (1000, 2000, 400))
        self.assertEqual(policy.thresholds(None, settings), (1000, 10_000, 5000))

    def test_cooling_order_probation_idle_popcount_size(self):
        proven_fresh = _slot(1, presence=0b111)
        proven_idle = _slot(2, presence=0b11100)
        newcomer_small = _slot(3, size=500, presence=0b1)
        newcomer_big = _slot(4, size=2000, presence=0b1)
        never = _slot(5, presence=0)
        order = [s.key for s in sorted([proven_fresh, proven_idle, newcomer_small, newcomer_big, never],
                                       key=policy.cooling_key)]
        self.assertEqual(order, [5, 4, 3, 2, 1])

    def test_plan_cooling_stops_at_target(self):
        slots = [_slot(i, size=1000) for i in range(5)]
        self.assertEqual(policy.plan_cooling(slots, 5000, 3200), [0, 1])
        self.assertEqual(policy.plan_cooling(slots, 3000, 3200), [])

    def test_plan_warming_only_proven_within_limit(self):
        proven = _slot(1, presence=0b11)
        hotter = _slot(2, presence=0b1111)
        newcomer = _slot(3, presence=0b1)
        self.assertEqual(policy.plan_warming([proven, hotter, newcomer], 1000, 2000), [2])
        self.assertEqual(policy.plan_warming([proven, hotter, newcomer], 1000, 3000), [2, 1])
        self.assertEqual(policy.plan_warming([newcomer], 0, 10_000), [])

    def test_chunk_span_and_crc_table(self):
        self.assertEqual(policy.chunk_span(10, 5, 1024, 5000), (0, 1024, 0))
        self.assertEqual(policy.chunk_span(1020, 10, 1024, 5000), (0, 2048, 0))
        self.assertEqual(policy.chunk_span(4900, 50, 1024, 5000), (4096, 904, 4))
        self.assertEqual(policy.chunk_span(100, 0, 1024, 5000), (100, 0, 0))
        data = bytes(range(256)) * 10
        table = policy.crc_table(data, 1024)
        self.assertEqual(len(table), policy.chunk_count(len(data), 1024))
        self.assertEqual(table[1], zlib.crc32(data[1024:2048]))
        self.assertEqual(policy.crc_of(data[:1024]), table[0])


class ModelTest(FmaosTestCase):
    def test_storages_have_identity_equality_only(self):
        a = Header(b'x')
        b = Header(b'x')
        self.assertNotEqual(a, b)
        self.assertEqual(a, a)
        body = FullBody(b'xyz', a)
        self.assertIs(body.header, a)

    def test_fixed_storage_never_changes(self):
        fixed = FixedStorage(Header(b'x'))
        self.assertIsInstance(fixed.get(), Header)
        with self.assertRaises(BlockStateError):
            fixed.compare_exchange(fixed.get(), Header(b'y'))

    def test_not_in_ram_is_false_but_distinct(self):
        self.assertFalse(NOT_IN_RAM)
        self.assertIsNot(NOT_IN_RAM, None)
        self.assertNotEqual(NOT_IN_RAM, b'')
        self.assertEqual(repr(NOT_IN_RAM), 'NOT_IN_RAM')


class SettingsTest(FmaosTestCase):
    def test_defaults_are_the_canon_numbers(self):
        s = KernelSettings()
        self.assertEqual((s.block_header_size, s.block_always_cold_threshold), (4096, 1 << 30))
        self.assertEqual((s.block_swap_start_percent, s.block_swap_start_bytes), (30, 32 << 30))
        self.assertEqual((s.block_swap_target_percent, s.block_swap_target_bytes), (50, 32 << 30))
        self.assertEqual((s.block_swap_hysteresis_percent, s.block_swap_hysteresis_bytes), (2, 1 << 30))
        self.assertEqual(s.block_swap_period, 60.0)
        self.assertEqual((s.block_corrupted_reaction, s.block_hash_check, s.block_hash_max_size), ('warn', False, 4 << 30))
        self.assertEqual((s.block_chunk_size, s.block_max_read_bytes, s.block_swap_dir), (4 << 20, 1 << 30, None))
        self.assertEqual((s.block_watch_limit, s.block_watch_exhausted_reaction), (512, 'warn'))

    def test_validation(self):
        for bad in (dict(block_header_size=0), dict(block_corrupted_reaction='ignore'), dict(block_swap_start_percent=101),
                    dict(block_hash_check='yes'), dict(block_swap_period=0), dict(block_header_size=10, block_always_cold_threshold=5),
                    dict(block_swap_hysteresis_bytes=100, block_swap_target_bytes=100), dict(block_swap_dir=''),
                    dict(block_max_read_bytes=100), dict(block_watch_limit=0),
                    dict(block_watch_exhausted_reaction='loud')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                KernelSettings(**bad)
        with self.assertRaises(TypeError):
            KernelSettings(block_unknown=1)


class WatchersTest(FmaosTestCase):
    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp(prefix='fmaos-watch-')
        self.addCleanup(lambda: shutil.rmtree(self.dir, ignore_errors=True))

    def _file(self, name, data=b'x' * 10):
        path = os.path.join(self.dir, name)
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def _check(self, watcher, path):
        self.assertEqual(watcher.drain(), ())
        with open(path, 'ab') as f:
            f.write(b'y')
        seen = []
        wait_until(lambda: seen.append(watcher.drain()) or bool(seen[-1]), 5.0)
        events = tuple(e for batch in seen for e in batch)
        self.assertIn(path, events)
        self.assertTrue(watcher.remove(path))
        self.assertFalse(watcher.remove(path))
        with open(path, 'ab') as f:
            f.write(b'z')
        watcher.close()

    def test_polling_watcher(self):
        path = self._file('a.bin')
        watcher = watchers.PollingWatcher((path,))
        self.assertEqual(watcher.kind, 'polling')
        self._check(watcher, path)

    def test_native_or_fallback_watcher(self):
        path = self._file('b.bin')
        watcher = watchers.create((path,))
        self.assertIn(watcher.kind, ('inotify', 'kqueue', 'directory_changes', 'polling'))
        self._check(watcher, path)

    def test_duplicates_collapse_and_rescan_wins(self):
        watcher = watchers.PollingWatcher()
        watcher._emit('/a')
        watcher._emit('/b')
        watcher._emit('/a')
        self.assertEqual(watcher.drain(), ('/a', '/b'))
        watcher._emit('/a')
        watcher._emit(watchers.RESCAN)
        self.assertEqual(watcher.drain(), (watchers.RESCAN,))
        watcher.close()
