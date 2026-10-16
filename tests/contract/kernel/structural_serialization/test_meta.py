# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11а §3.2: мета — три области с владельцами через машину меты, Value-набор целиком, лимиты 011 обеими
сторонами, режим «только видимые владельцу»; на стороне без ядра владельцы — непрозрачные строки."""
import datetime
import decimal
import fractions

from kernel.entities.meta import DOOR_DETACHED, AREA_GLOBAL, AREA_LOCAL, AREA_SEMILOCAL, Meta, MetaKey
from kernel.serialization import DepthLimitError, Record, kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.structural import (LABEL_META, META_VISIBLE, DetachedUnpackContext, KernelUnpackContext,
                                             PackContext, StructureError)
from tests.contract.kernel.structural_serialization._support import StructuralContractCase, as_module, modes

RICH = {'dec': decimal.Decimal('-1.10'), 'frac': fractions.Fraction(1, 3),
        'when': datetime.datetime(2026, 9, 25, 12, 30, 15, 123456, tzinfo=datetime.timezone.utc),
        'span': datetime.timedelta(days=1, microseconds=7), 'tuple': (1, (2, 3)), 'set': {1, 2},
        'nested': {'k': [True, None, 2.5], (1, 'x'): 'v'}, 'big': 3 ** 100}


def three_areas():
    """Мета с ключами всех трёх областей от двух модулей и ядра."""
    meta = Meta(DOOR_DETACHED)
    with as_module('mod_a'):
        meta.set(AREA_GLOBAL, 'g', 1)
        meta.set(AREA_SEMILOCAL, 's', 'from_a')
        meta.set(AREA_LOCAL, 'l', 'local_a')
    with as_module('mod_b'):
        meta.set(AREA_LOCAL, 'l', 'local_b')
        meta.set(AREA_SEMILOCAL, 'rich', RICH)
    meta.set(AREA_SEMILOCAL, 'k', 'kernel_owned')
    return meta


def raw(meta):
    return {(key.area, key.name, key.owner): value for key, value in meta.all_pairs_raw()}


class MetaRoundTripTest(StructuralContractCase):
    def test_three_areas_and_owners_survive_through_the_meta_machine(self):
        kernel = self.make_kernel_for_structures()
        meta = three_areas()
        record = PackContext(modes(), kernel=kernel).pack_meta_non_atomic(meta)
        self.assertEqual(record.label, LABEL_META)
        block = kernel_serialize_non_atomic((record,))
        (back_record,), _ = kernel_deserialize_non_atomic(block)
        restored = KernelUnpackContext(kernel).unpack_non_atomic(back_record)
        self.assertIsInstance(restored, Meta)
        self.assertEqual(raw(restored), raw(meta))
        self.assertEqual(restored.get(AREA_SEMILOCAL, 'rich')['tuple'], (1, (2, 3)))
        self.assertIs(type(restored.get(AREA_SEMILOCAL, 'rich')['set']), set)
        with as_module('mod_b'):
            self.assertEqual(restored.get(AREA_LOCAL, 'l'), 'local_b', 'локальный ключ mod_b виден только ему')
        with as_module('mod_a'):
            self.assertEqual(restored.get(AREA_LOCAL, 'l'), 'local_a')
            with self.assertRaises(PermissionError):
                restored.set(AREA_SEMILOCAL, 'rich', 0)       # владелец полулокального — mod_b, как и был
        self.assert_no_warnings(kernel)

    def test_visible_mode_carries_only_what_the_packer_sees(self):
        kernel = self.make_kernel_for_structures()
        meta = three_areas()
        with as_module('mod_a'):
            record = PackContext(modes(meta_areas=META_VISIBLE), kernel=kernel).pack_meta_non_atomic(meta)
        restored = KernelUnpackContext(kernel).unpack_non_atomic(record)
        keys = set(raw(restored))
        self.assertIn((AREA_LOCAL, 'l', 'mod_a'), keys)
        self.assertNotIn((AREA_LOCAL, 'l', 'mod_b'), keys, 'чужой локальный ключ не едет')
        self.assertIn((AREA_SEMILOCAL, 'rich', 'mod_b'), keys, 'полулокальные чужие читают все')
        self.assertIn((AREA_GLOBAL, 'g', None), keys)

    def test_limits_of_011_are_enforced_on_write_and_on_read(self):
        kernel = self.make_kernel_for_structures()
        deep = []
        for _ in range(40):
            deep = [deep]
        meta = Meta(DOOR_DETACHED)
        meta.set(AREA_GLOBAL, 'deep', deep)
        record = PackContext(modes(), kernel=kernel).pack_meta_non_atomic(meta)
        with self.assertRaises(DepthLimitError):
            kernel_serialize_non_atomic((record,))
        bad_name = Record(LABEL_META, (1, (('global', 'bad/name', None, 1),)))
        with self.assertRaises(StructureError):
            KernelUnpackContext(kernel).unpack_non_atomic(bad_name)
        bad_value = Record(LABEL_META, (1, (('global', 'ok', None, b'bytes'),)))
        with self.assertRaises(StructureError):
            KernelUnpackContext(kernel).unpack_non_atomic(bad_value)

    def test_side_without_kernel_carries_owners_as_opaque_strings(self):
        kernel = self.make_kernel_for_structures()
        meta = three_areas()
        record = PackContext(modes(), kernel=kernel).pack_meta_non_atomic(meta)
        detached = DetachedUnpackContext().unpack_non_atomic(record)
        self.assertIsInstance(detached, Meta)
        self.assertEqual(raw(detached), raw(meta), 'сторона без ядра несёт мету как данные')
        again = PackContext(modes()).pack_meta_non_atomic(detached)
        self.assertEqual(again, record, 'и возвращает её нетронутой')
        owners = {key.owner for key, _ in detached.all_pairs_raw()}
        self.assertEqual(owners, {None, 'mod_a', 'mod_b', 'kernel'}, 'владельцы приехали строками, как были')
        self.assertEqual(MetaKey(AREA_SEMILOCAL, 'rich', 'mod_b').full, '*mod_b/rich')
