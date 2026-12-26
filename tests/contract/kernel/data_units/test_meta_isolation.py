# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Изменяемые значения, передача владельца, копии до рождения ID."""
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import (AREA_GLOBAL, AREA_SEMILOCAL, AREA_LOCAL, DOOR_DETACHED, MERGE_KEEP, MERGE_OVERWRITE,
                                  MERGE_STRICT, OP_SET, Meta, MetaAccessError, MetaMutation, MetaScopeHeldError)
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module


class MetaIsolationTest(UnitsContractCase):
    def test_nested_values_do_not_escape_on_any_read_or_failed_cas(self):
        k = self.make_units_kernel()
        chunk = TextChunk('a')
        m = chunk.meta
        original = {'nested': ([1],)}
        observed = []
        self.subscribe(k, 'after_kernel_change_chunk_meta_atomic', lambda p: observed.extend(p.changes))
        with as_module('a'):
            m.set_many(AREA_SEMILOCAL, [('flag', original)])
            failed = m.compare_exchange(AREA_SEMILOCAL, 'flag', 2, 0)
            copy = k.activities.kernel_copy_chunk_atomic(chunk)
        with as_module('b'):
            for value in (original, observed[0].new, failed, m.values()[0], m.pairs()[0][1],
                          m.get(AREA_SEMILOCAL, 'flag'), m.try_get(AREA_SEMILOCAL, 'flag')[1],
                          m.get_many(AREA_SEMILOCAL, ['flag'])[0][1], m.find_visible('flag')[1]):
                value['nested'][0].append(2)
            self.assertEqual(m.values(), ({'nested': ([1],)},))
            self.assertEqual(copy.meta.values(), m.values())
            mutation = MetaMutation(OP_SET, AREA_SEMILOCAL, 'flag', 'a', value=0)
            for operation in (m.all_pairs_raw, m.all_value_pairs_raw, m.held_keys_raw,
                              lambda: m.door.apply(m, mutation), lambda: Meta(DOOR_DETACHED).initialize_raw(())):
                with self.assertRaises(MetaAccessError):
                    operation()
        with as_module('a'):
            m.exchange(AREA_SEMILOCAL, 'flag', 3)
            self.assertEqual(copy.meta.get(AREA_SEMILOCAL, 'flag'), {'nested': ([1],)})

    def test_conflicts_and_scope_are_transactional(self):
        self.make_units_kernel()
        dest, src = Meta(DOOR_DETACHED), Meta(DOOR_DETACHED)
        for owner, meta in (('a', dest), ('b', src)):
            with as_module(owner):
                meta.set(AREA_LOCAL, 'same', owner)
                meta.set(AREA_SEMILOCAL, 'marker', 1)
        dest.set(AREA_GLOBAL, 'keep', [42])
        before = dest.all_pairs_raw()
        with self.assertRaises(MetaAccessError):
            dest._copy_from(src, clear=True, on_owner_conflict=MERGE_STRICT)
        self.assertEqual(dest.all_pairs_raw(), before)
        dest._copy_from(src, clear=False, on_owner_conflict=MERGE_KEEP)
        self.assertEqual({key.owner for key, _ in dest.all_pairs_raw() if key.area == AREA_LOCAL}, {'a', 'b'})
        self.assertEqual([key.owner for key, _ in dest.all_pairs_raw() if key.area == AREA_SEMILOCAL], ['a'])
        with dest.scope(AREA_GLOBAL, 'held'):
            with self.assertRaises(MetaScopeHeldError):
                dest._copy_from(src, clear=True, on_owner_conflict=MERGE_OVERWRITE)
            self.assertEqual(dest.get(AREA_GLOBAL, 'keep'), [42])
        dest._copy_from(src, clear=True, on_owner_conflict=MERGE_OVERWRITE)
        dest._copy_from(dest, clear=True, on_owner_conflict=MERGE_STRICT)
        self.assertEqual(dict(dest.all_pairs_raw()), dict(src.all_pairs_raw()))
        dest._copy_from(Meta(DOOR_DETACHED), clear=True, on_owner_conflict=MERGE_STRICT)
        self.assertEqual(dest.all_pairs_raw(), ())

    def test_copy_lazy_tail_three_intentions(self):
        k = self.make_units_kernel()
        with as_module('a'):
            for original in (TextChunk('test', id_tail='План (2)'),
                             k.activities.kernel_create_binary_chunk_from_bytes_atomic(b'abc', id_tail='План (2)')):
                copy = k.activities.kernel_copy_chunk_atomic
                clones = copy(original), copy(original, id_tail=None), copy(original, id_tail='План')
                self.assertFalse(any(c.identifier_generated for c in (original, *clones)))
                self.assertEqual([c.custom_tail for c in clones], ['План (2)', None, 'План'])
                self.assertEqual(len({c.id for c in (original, *clones)}), 4)
                self.assertTrue(all(c.meta is not original.meta for c in clones))
