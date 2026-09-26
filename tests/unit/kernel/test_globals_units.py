# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Unit-тесты низкого и высокого слоя хранилища глобальных (замысел реализации; канон — в contract-тестах):
аллокатор кластера, copy-on-write ручки, пересборка после смерти посреди записи, каталог с надгробиями и
переупаковкой в другую половину, правила имён и значений, настройки."""
import datetime
import decimal
import importlib

from kernel.globals.errors import GlobalVariableNameError, GlobalVariableValueError
from kernel.globals.values import is_kernel_name, normalize_name, validate_value
from kernel.settings import KernelSettings
from tests.base import FmaosTestCase

layout = importlib.import_module('kernel.acts.builtin.global.layout')
cluster_mod = importlib.import_module('kernel.acts.builtin.global.cluster')
catalog_mod = importlib.import_module('kernel.acts.builtin.global.catalog')
ClusterView = cluster_mod.ClusterView
Catalog = catalog_mod.Catalog


def fresh_cluster(size=8192, fat=False):
    buf = bytearray(size)
    ClusterView.format(buf, 3, 7, size, fat)
    return buf, ClusterView(buf, 3, 7)


class ClusterTest(FmaosTestCase):
    def test_put_read_replace_free(self):
        _buf, view = fresh_cluster()
        handle = view.put(b'first')
        self.assertEqual(view.read(handle), b'first')
        self.assertEqual(view.live_count(), 1)
        self.assertTrue(view.replace(handle, b'second value, longer'))
        self.assertEqual(view.read(handle), b'second value, longer')
        view.free(handle)
        self.assertIsNone(view.read(handle))
        self.assertEqual(view.live_count(), 0)
        self.assertEqual(view.used_bytes(), 0)

    def test_full_cluster_refuses_and_freed_space_is_reused_with_coalescing(self):
        _buf, view = fresh_cluster(4096)
        handles = []
        while True:
            handle = view.put(b'x' * 200)
            if handle is None:
                break
            handles.append(handle)
        self.assertGreater(len(handles), 5)
        self.assertIsNone(view.put(b'y' * 300), 'места нет — None, не порча')
        for handle in handles[1:4]:                      # три соседних блока → один свободный после слияния
            view.free(handle)
        big = view.put(b'z' * 600)
        self.assertIsNotNone(big, 'соседние свободные блоки сливаются под больший')
        self.assertEqual(view.read(big), b'z' * 600)
        for handle in (handles[0],) + tuple(handles[4:]):
            self.assertEqual(view.read(handle), b'x' * 200, 'соседи не задеты')

    def test_fat_cluster_has_a_single_handle(self):
        _buf, view = fresh_cluster(8192, fat=True)
        self.assertEqual(view.capacity, 1)
        self.assertIsNotNone(view.put(b'a'))
        self.assertIsNone(view.put(b'b'), 'толстый кластер — одна переменная')

    def test_death_between_new_block_and_handle_publication_leaves_old_value_and_a_leak(self):
        buf, view = fresh_cluster()
        handle = view.put(b'old')
        view._alloc(b'new-but-unpublished', handle + 1)   # писатель убит до публикации ручки
        self.assertEqual(view.read(handle), b'old', 'читатель видит старое целиком')
        freed = view.rebuild()
        self.assertEqual(freed, 1, 'утечка (блок без указывающей ручки) освобождена')
        self.assertEqual(view.read(handle), b'old')
        self.assertEqual(view.live_count(), 1)

    def test_death_after_publication_before_freeing_old_leaves_new_value_and_a_leak(self):
        buf, view = fresh_cluster()
        handle = view.put(b'old')
        old_at = layout.WORD.unpack_from(buf, layout.CLUSTER_HEADER + handle * layout.HANDLE)[0]
        new_at = view._alloc(b'new', handle + 1)
        layout.WORD.pack_into(buf, layout.CLUSTER_HEADER + handle * layout.HANDLE, new_at)   # опубликовано, старый не освобождён
        self.assertEqual(view.read(handle), b'new')
        self.assertEqual(view.rebuild(), 1)
        self.assertEqual(layout.U64.unpack_from(buf, old_at + layout.B_OWNER)[0], 0, 'старый блок свободен')
        self.assertEqual(view.read(handle), b'new')

    def test_rebuild_truncates_at_a_garbage_block_header(self):
        buf, view = fresh_cluster()
        keep = view.put(b'keep')
        lost = view.put(b'lost')
        lost_at = layout.WORD.unpack_from(buf, layout.CLUSTER_HEADER + lost * layout.HANDLE)[0]
        layout.U64.pack_into(buf, lost_at + layout.B_SIZE, 3)     # зомби-запись поверх заголовка
        view.rebuild()
        self.assertEqual(view.read(keep), b'keep')
        self.assertIsNone(view.read(lost), 'значение за битым заголовком недостоверно — ручка освобождена')


class CatalogTest(FmaosTestCase):
    def make(self, capacity=16):
        control = layout.ControlLayout(2, capacity, 64)
        buf = bytearray(control.size)
        return buf, Catalog(buf, control)

    def test_insert_candidates_remove_tombstone_reuse(self):
        _buf, catalog = self.make()
        h = catalog_mod.name_hash('alpha')
        catalog.insert(h, catalog_mod.pack_place(1, 5))
        self.assertEqual(tuple(place for _slot, place in catalog.candidates(h)), (catalog_mod.pack_place(1, 5),))
        slot = catalog.candidates(h)[0][0]
        catalog.remove(slot)
        self.assertEqual(catalog.candidates(h), ())
        self.assertEqual((catalog.live(), catalog.dead()), (0, 1))
        catalog.insert(h, catalog_mod.pack_place(0, 2))
        self.assertEqual((catalog.live(), catalog.dead()), (1, 0), 'надгробие занято повторно')

    def test_repack_moves_to_the_other_half_and_keeps_live_entries(self):
        buf, catalog = self.make(16)
        names = [f'n{i}' for i in range(10)]
        for i, name in enumerate(names):
            catalog.insert(catalog_mod.name_hash(name), catalog_mod.pack_place(0, i))
        for name in names[:5]:
            h = catalog_mod.name_hash(name)
            catalog.remove(catalog.candidates(h)[0][0])       # > capacity/4 надгробий → переупаковка
        self.assertEqual(layout.WORD.unpack_from(buf, layout.H_CATALOG_ACTIVE)[0], 1, 'опубликована другая половина')
        self.assertEqual((catalog.live(), catalog.dead()), (5, 0))
        for i, name in enumerate(names[5:], start=5):
            places = [place for _slot, place in catalog.candidates(catalog_mod.name_hash(name))]
            self.assertEqual(places, [catalog_mod.pack_place(0, i)])

    def test_place_packing_and_hash_floor(self):
        self.assertEqual(catalog_mod.unpack_place(catalog_mod.pack_place(12, 34)), (12, 34))
        self.assertGreaterEqual(catalog_mod.name_hash(''), 2)
        self.assertEqual(catalog_mod.name_hash('x'), catalog_mod.name_hash('x'), 'хеш детерминирован между процессами')


class ValuesTest(FmaosTestCase):
    def test_names(self):
        self.assertEqual(normalize_name('KERNEL_Pause'), 'kernel_pause')
        self.assertTrue(is_kernel_name(normalize_name('Kernel_X')))
        self.assertFalse(is_kernel_name('kernelx'))
        for bad in ('', 7, 'x' * 1025, '\udc80'):
            with self.assertRaises(GlobalVariableNameError):
                normalize_name(bad)

    def test_values(self):
        for good in (None, True, 2 ** 1024, 1.5, decimal.Decimal('1.5'), 'x', datetime.datetime(2026, 1, 1),
                     datetime.timedelta(1), [1, 'a', datetime.timedelta(0)], (1,), {'a': None, 1: 2.0}, {1, 'b'}):
            self.assertIs(validate_value(good), good)
        # Предел «экспонента ≤ 1000 знаков» (концепт 040) в Python недостижим: контекст `decimal` не создаёт числа с
        # экспонентой длиннее 6 знаков — проверка в `values` остаётся страховкой для чужих контекстов.
        for bad in (b'', {(1,)}, frozenset(), [[1]], {'a': [1]}, {(1,): 1}, 2 ** 1024 + 1,
                    decimal.Decimal('1' * 257), object()):
            with self.assertRaises(GlobalVariableValueError):
                validate_value(bad)


class SettingsTest(FmaosTestCase):
    def test_globals_settings_are_validated(self):
        with self.assertRaises(ValueError):
            KernelSettings(globals_min_free_clusters=5, globals_max_free_clusters=4)
        with self.assertRaises(ValueError):
            KernelSettings(globals_cluster_bytes=1024)
        with self.assertRaises(ValueError):
            KernelSettings(globals_segment='')
        self.assertEqual(KernelSettings().globals_cluster_bytes, 1024 * 1024)


class SegmentReserveTest(FmaosTestCase):
    def test_out_of_shared_memory_is_an_os_error_at_creation_not_a_sigbus_later(self):
        """`/dev/shm` переполнен → `OSError` при создании сегмента, сегмент убран (а не SIGBUS на первом касании)."""
        import errno
        import os
        import secrets
        import sync.shared_memory as shared_memory
        if getattr(os, 'posix_fallocate', None) is None:
            self.skipTest('posix_fallocate на этой ОС нет — выделение ленивое')
        name = f'fmt{secrets.token_hex(4)}'

        def no_space(fd, offset, length):
            raise OSError(errno.ENOSPC, 'No space left on device')
        saved = os.posix_fallocate
        os.posix_fallocate = no_space
        try:
            with self.assertRaises(OSError) as caught:
                shared_memory.SharedSegment.create(name, 1 << 20)
        finally:
            os.posix_fallocate = saved
        self.assertEqual(caught.exception.errno, errno.ENOSPC)
        self.assertIn('/dev/shm', str(caught.exception))
        with self.assertRaises(FileNotFoundError):
            shared_memory.SharedSegment.attach(name)
