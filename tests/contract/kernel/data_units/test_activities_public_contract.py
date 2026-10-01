# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контракт комнат у менеджера активностей публичный: функции с классом атомарности в имени, приватных дверей для
менеджера тулов нет (ревизия 1.1–1.10, этап 6, F-21; вердикт архитектора; арх 040 §1, §1.1). Обращения менеджера
тулов к приватному другой подсистемы ловит правило линтера `foreign_private_access`."""
from kernel.activities.manager import KernelActivityManager
from tests.base import FmaosTestCase

POSTFIXES = ('_atomic', '_long_atomic', '_async', '_non_atomic')
ROOM_CONTRACT = ('kernel_configure_room_root_atomic', 'kernel_place_message_atomic', 'kernel_finish_activity_atomic',
                 'kernel_delete_room_contents_long_atomic', 'kernel_get_activities_of_tool_atomic',
                 'kernel_wait_activity_gone_async', 'kernel_try_get_activity_atomic')


class ActivitiesPublicContractTest(FmaosTestCase):
    def test_room_contract_functions_are_public_with_postfixes(self):
        for name in ROOM_CONTRACT:
            with self.subTest(name=name):
                self.assertTrue(callable(getattr(KernelActivityManager, name, None)), name)
                self.assertTrue(name.endswith(POSTFIXES), name)
        for private in ('_configure_room_root_atomic', '_delete_by_harness', '_delete_room_contents_long_atomic'):
            self.assertFalse(hasattr(KernelActivityManager, private), private)
