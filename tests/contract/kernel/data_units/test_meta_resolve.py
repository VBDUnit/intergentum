# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Разрешение полулокального ключа (арх 011 §2): имя без держателя при первой записи достаётся пишущему; дальше
чтение и запись любого вызывающего разрешаются в один хранимый ключ держателя — читать могут все, писать только он."""
from kernel.entities.meta import DOOR_DETACHED, AREA_SEMILOCAL, Meta, MetaAccessError
from tests.contract.kernel.data_units._support import UnitsContractCase, as_module


class MetaResolveTest(UnitsContractCase):
    def test_read_and_write_resolve_to_the_holder_key(self):
        self.make_units_kernel()
        meta = Meta(DOOR_DETACHED)
        with as_module('files'):
            meta.set(AREA_SEMILOCAL, 'state', 'busy')
        self.assertEqual([key.full for key, _ in meta.all_pairs_raw()], ['*files/state'])
        with as_module('other'):
            self.assertEqual(meta.get(AREA_SEMILOCAL, 'state'), 'busy', 'чтение чужого — по ключу держателя')
            with self.assertRaises(MetaAccessError):
                meta.set(AREA_SEMILOCAL, 'state', 'free')
        with as_module('files'):
            meta.set(AREA_SEMILOCAL, 'state', 'free')
        self.assertEqual([(key.full, value) for key, value in meta.all_pairs_raw()], [('*files/state', 'free')])
