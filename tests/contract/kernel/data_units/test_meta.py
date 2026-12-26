# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.7 §3.3: `Value` без `bytes`; три области и префикс из идентичности; атомарные операции; скоупы с
эпохами; гибридные ключи; замок `Meta` — самый внутренний."""
import datetime
import decimal
import fractions

from kernel.entities.meta import (DOOR_DETACHED, AREA_GLOBAL, AREA_LOCAL, AREA_SEMILOCAL, Meta, MetaAccessError, MetaKeyError,
                                  MetaValueError, split_value)
from sync.errors import LockHierarchyError
from tests.contract.kernel.data_units._support import stored_pairs
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module


class MetaValueTest(UnitsContractCase):
    def test_bytes_and_foreign_types_are_refused_closed_set_is_accepted(self):
        kernel = self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('a'):
            for bad in (b'x', bytearray(b'x'), memoryview(b'x'), object(), {1: b'x'}, [set([b'y'])]):
                with self.assertRaises(MetaValueError):
                    meta.set(AREA_GLOBAL, 'k', bad)
            with self.assertRaises(MetaValueError):
                meta.set(AREA_GLOBAL, 'k', {1.5: 'float key is not allowed'})
            good = {'n': 1, 'f': 1.5, 'b': True, 's': 'text', 'none': None, 'd': decimal.Decimal('1.1'),
                    'fr': fractions.Fraction(1, 3), 'dt': datetime.datetime(2026, 1, 1), 'td': datetime.timedelta(1),
                    'l': [1, (2, 3)], 't': (1,), 'set': {1, 2}, 'nested': {('a', 1): {True: 'x'}}}
            meta.set(AREA_GLOBAL, 'k', good)
            self.assertEqual(meta.get(AREA_GLOBAL, 'k'), good)
            cyclic = []
            cyclic.append(cyclic)
            with self.assertRaises(MetaValueError):
                meta.set(AREA_GLOBAL, 'k', cyclic)
        self.assertTrue(kernel.is_alive())

    def test_key_alphabet_and_casefold(self):
        kernel = self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('a'):
            for bad in ('', '1abc', 'a/b', 'a*b', 'с кириллицей', 'a b', 5):
                with self.assertRaises(MetaKeyError):
                    meta.set(AREA_GLOBAL, bad, 1)
            meta.set(AREA_GLOBAL, 'Inference.Hidden', True)
            self.assertTrue(meta.has(AREA_GLOBAL, 'inference.hidden'))
            self.assertEqual(meta.get(AREA_GLOBAL, 'INFERENCE.HIDDEN'), True)
        self.assertTrue(kernel.is_alive())


class MetaAreasTest(UnitsContractCase):
    def test_foreign_local_is_invisible_and_semilocal_is_read_only_for_others(self):
        kernel = self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('a'):
            meta.set(AREA_LOCAL, 'a.kitchen', 1)
            meta.set(AREA_SEMILOCAL, 'a.state', 'busy')
            meta.set(AREA_GLOBAL, 'type', 'tool')
        with as_module('b'):
            names = sorted(key.name for key in meta.keys())
            self.assertEqual(names, ['a.state', 'type'], 'чужой локальный не существует даже в перечислении')
            self.assertFalse(meta.has(AREA_LOCAL, 'a.kitchen'))
            self.assertEqual(meta.try_get(AREA_LOCAL, 'a.kitchen'), (False, None))
            self.assertEqual(meta.get(AREA_SEMILOCAL, 'a.state'), 'busy', 'полулокальный читают все')
            for op in (lambda: meta.set(AREA_SEMILOCAL, 'a.state', 'idle'),
                       lambda: meta.delete(AREA_SEMILOCAL, 'a.state'),
                       lambda: meta.increment(AREA_SEMILOCAL, 'a.state'),
                       lambda: meta.exchange(AREA_SEMILOCAL, 'a.state', 1),
                       lambda: meta.compare_exchange(AREA_SEMILOCAL, 'a.state', 'busy', 'idle'),
                       lambda: meta.scope(AREA_SEMILOCAL, 'a.state').__enter__()):
                with self.assertRaises(MetaAccessError):
                    op()
            self.assertEqual(meta.get(AREA_SEMILOCAL, 'a.state'), 'busy')
            meta.set(AREA_GLOBAL, 'type', 'system')       # глобальный пишут все
            with self.assertRaises(MetaAccessError):
                meta.set(AREA_SEMILOCAL, 'a.state', 'x')  # не занять чужое публичное поле
        with as_module('a'):
            self.assertEqual(sorted(key.name for key in meta.keys()), ['a.kitchen', 'a.state', 'type'])
            self.assertEqual(meta.get(AREA_GLOBAL, 'type'), 'system')
        self.assertTrue(kernel.is_alive())

    def test_prefix_comes_from_identity_and_cannot_be_forged(self):
        kernel = self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('a'):
            for forged in ('b/key', '*b/key', 'b/', '*a/key'):
                with self.assertRaises(MetaKeyError):
                    meta.set(AREA_GLOBAL, forged, 1)
                with self.assertRaises(MetaKeyError):
                    meta.set(AREA_LOCAL, forged, 1)
            meta.set(AREA_LOCAL, 'key', 1)
        with as_module('b'):
            meta.set(AREA_LOCAL, 'key', 2)               # то же голое имя, другой владелец — другой ключ
            self.assertEqual(meta.get(AREA_LOCAL, 'key'), 2)
        with as_module('a'):
            self.assertEqual(meta.get(AREA_LOCAL, 'key'), 1)
        self.assertTrue(kernel.is_alive())

    def test_kernel_identity_without_module_frame_is_the_kernel(self):
        kernel = self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        meta.set(AREA_SEMILOCAL, 'simple_category', ('fs',))
        with as_module('x'):
            self.assertEqual(meta.get(AREA_SEMILOCAL, 'simple_category'), ('fs',))
            with self.assertRaises(MetaAccessError):
                meta.set(AREA_SEMILOCAL, 'simple_category', ())
        self.assertEqual(next(key.owner for key in meta.keys()), 'kernel')
        self.assertTrue(kernel.is_alive())


class MetaAtomicsTest(UnitsContractCase):
    def test_interlocked_semantics_return_previous_and_coerce(self):
        kernel = self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('a'):
            self.assertIsNone(meta.increment(AREA_GLOBAL, 'n'))         # ключа не было → предыдущее None, стало 1
            self.assertEqual(meta.get(AREA_GLOBAL, 'n'), 1)
            self.assertEqual(meta.add(AREA_GLOBAL, 'n', 5), 1)
            self.assertEqual(meta.decrement(AREA_GLOBAL, 'n'), 6)
            meta.set(AREA_GLOBAL, 'n', 'text')
            self.assertEqual(meta.increment(AREA_GLOBAL, 'n'), 'text')   # не-число считается нулём
            self.assertEqual(meta.get(AREA_GLOBAL, 'n'), 1)
            meta.set(AREA_GLOBAL, 'n', 2.9)
            meta.increment(AREA_GLOBAL, 'n')
            self.assertEqual(meta.get(AREA_GLOBAL, 'n'), 3)              # усечение дробной части
            self.assertEqual(meta.exchange(AREA_GLOBAL, 'n', 'z'), 3)
            self.assertEqual(meta.compare_exchange(AREA_GLOBAL, 'n', 'other', 'w'), 'z')
            self.assertEqual(meta.get(AREA_GLOBAL, 'n'), 'z', 'не равно образцу — не заменено')
            self.assertEqual(meta.compare_exchange(AREA_GLOBAL, 'n', 'z', 'w'), 'z')
            self.assertEqual(meta.get(AREA_GLOBAL, 'n'), 'w')
            self.assertEqual(meta.try_delete(AREA_GLOBAL, 'n'), (True, 'w'))
            self.assertEqual(meta.try_delete(AREA_GLOBAL, 'n'), (False, None))
            self.assertEqual(meta.try_get(AREA_GLOBAL, 'n'), (False, None))
            with self.assertRaises(MetaKeyError):
                meta.get(AREA_GLOBAL, 'n')
            with self.assertRaises(MetaKeyError):
                meta.delete(AREA_GLOBAL, 'n')
        self.assertTrue(kernel.is_alive())


def _scope_records(meta, name):
    """Записи скоупов ключа в хранилище (сырой дверью ядра — модулю они не видны)."""
    for key, value in stored_pairs(meta):
        if key.name == name:
            return split_value(value)[2]
    return ()


class MetaScopeTest(UnitsContractCase):
    def test_scope_exits_on_exception_and_nests_as_a_counter(self):
        kernel = self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('a'):
            self.assertFalse(meta.is_in_scope(AREA_GLOBAL, 'inference.disable'))
            with meta.scope(AREA_GLOBAL, 'inference.disable'):
                self.assertTrue(meta.is_in_scope(AREA_GLOBAL, 'inference.disable'))
                with meta.scope(AREA_GLOBAL, 'inference.disable'):
                    self.assertEqual(len(_scope_records(meta, 'inference.disable')), 2, 'список записей')
                    self.assertFalse(meta.has(AREA_GLOBAL, 'inference.disable'), 'записи скоупов модулю не видны')
                self.assertTrue(meta.is_in_scope(AREA_GLOBAL, 'inference.disable'))
            self.assertFalse(meta.is_in_scope(AREA_GLOBAL, 'inference.disable'))
            self.assertFalse(meta.has(AREA_GLOBAL, 'inference.disable'), 'последний выход убирает ключ')
            with self.assertRaises(RuntimeError):
                with meta.scope(AREA_GLOBAL, 'inference.disable'):
                    raise RuntimeError('boom')
            self.assertFalse(meta.is_in_scope(AREA_GLOBAL, 'inference.disable'), 'исключение внутри — запись удалена')
        self.assertTrue(kernel.is_alive())

    def test_foreign_epoch_record_is_dead_unless_flagged_and_gets_cleaned(self):
        kernel = self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('a'):
            with meta.scope(AREA_GLOBAL, 'k', legit_across_epochs=True):
                with meta.scope(AREA_GLOBAL, 'k'):
                    kernel.activities.kernel_advance_world_epoch_atomic()   # мир заменён загрузкой снимка
                    self.assertTrue(meta.is_in_scope(AREA_GLOBAL, 'k'), 'жива запись с флагом')
                    self.assertEqual(len(_scope_records(meta, 'k')), 1, 'труп чужой эпохи вычищен при чтении')
        with as_module('b'):
            with meta.scope(AREA_GLOBAL, 'j'):
                kernel.activities.kernel_advance_world_epoch_atomic()
                self.assertFalse(meta.is_in_scope(AREA_GLOBAL, 'j'), 'без флага — труп')
            self.assertFalse(meta.has(AREA_GLOBAL, 'j'))

    def test_hybrid_key_is_active_when_number_positive_or_live_record(self):
        kernel = self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('roles'):
            meta.increment(AREA_GLOBAL, 'compress.disable')             # протокольный писатель — число
        with as_module('guard'):
            self.assertTrue(meta.is_in_scope(AREA_GLOBAL, 'compress.disable'))
            with meta.scope(AREA_GLOBAL, 'compress.disable'):           # скоуп поверх числа
                self.assertTrue(meta.is_in_scope(AREA_GLOBAL, 'compress.disable'))
                with as_module('roles'):
                    meta.decrement(AREA_GLOBAL, 'compress.disable')
                self.assertTrue(meta.is_in_scope(AREA_GLOBAL, 'compress.disable'), 'число 0, запись жива')
            self.assertFalse(meta.is_in_scope(AREA_GLOBAL, 'compress.disable'))
        self.assertTrue(kernel.is_alive())

    def test_meta_lock_is_the_innermost_level(self):
        """Держу замок меты — беру замок ядра: сторож иерархии (verbose) отказывает."""
        kernel = self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with meta._store._lock.held(lambda: True):
            with self.assertRaises(LockHierarchyError):
                kernel.activities.kernel_activity_exists_atomic(None)
