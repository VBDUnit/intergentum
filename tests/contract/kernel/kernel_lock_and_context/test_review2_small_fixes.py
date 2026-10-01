# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Мелкие находки второго ревью одним файлом: R-14 — `kernel_try_get_activity_atomic` по конвенции `try_*`;
S-04 — неизвестный префикс у идентификатора с хвостом автора; A-04 — имена встроенных актов объявлены публично в
`kernel/acts/names.py`, и каждое имя там зарегистрировано; A-06 — регистр путей менеджера блоков — по платформе,
узнанной актом `sys.platform`, преобразование — чистая строка."""
from kernel.acts import names as act_names
from kernel.blocks import normalize_path
from kernel.entities.identifiers import IdentifierError, custom_tail, new_identifier_with_custom_tail
from tests.contract.kernel.data_units._support import UnitsContractCase


class SmallFixesTest(UnitsContractCase):
    def test_try_get_activity_follows_the_try_convention(self):
        kernel = self.make_units_kernel()
        room_id, root = self.room(kernel)
        found, activity = kernel.activities.kernel_try_get_activity_atomic(root)
        self.assertTrue(found)
        self.assertEqual(activity.id, root)
        self.assertEqual(kernel.activities.kernel_try_get_activity_atomic('not-an-id'), (False, None))
        kernel.activities.kernel_delete_room_long_atomic(room_id)
        self.assertEqual(kernel.activities.kernel_try_get_activity_atomic(root), (False, None))

    def test_unknown_prefix_with_custom_tail_is_an_identifier_error(self):
        self.make_units_kernel()
        with self.assertRaises(IdentifierError):
            new_identifier_with_custom_tail('zzz', 'x')
        self.assertEqual(custom_tail(new_identifier_with_custom_tail('msg', 'x')), 'x')

    def test_every_public_act_name_is_registered(self):
        kernel = self.make_units_kernel()
        constants = {name: value for name, value in vars(act_names).items() if name.endswith('_ACT_NAME')}
        self.assertGreaterEqual(len(constants), 8)
        for name, value in constants.items():
            with self.subTest(name=name):
                self.assertTrue(kernel.acts.kernel_act_exists_atomic(value), value)
        for value in act_names.BLOCK_ACT_NAMES:
            self.assertTrue(kernel.acts.kernel_act_exists_atomic(value), value)

    def test_path_case_follows_the_platform_flag_not_the_host_os(self):
        self.assertEqual(normalize_path('/Tmp//X/../Y', case_insensitive=False), '/Tmp/Y')
        self.assertEqual(normalize_path('/Tmp//X/../Y', case_insensitive=True), '/tmp/y')
        with self.assertRaises(ValueError):
            normalize_path('relative', case_insensitive=False)
        kernel = self.make_units_kernel()
        system = kernel.acts.kernel_get_act_atomic(act_names.PLATFORM_ACT_NAME).run().value.system
        self.assertEqual(kernel.blocks.case_insensitive_paths, system == 'Windows')
