# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер тулов ходит к менеджеру активностей только публичными функциями с классом атомарности в имени
(ревизия 1.1–1.10, этап 6, F-21; арх 040 §1, §1.1). Приватные вызовы, оставшиеся до вердикта архитектора
(§7.4 п.7 ревью), помечены `CANON-QUESTION` строкой выше или на той же строке."""
import inspect
import pathlib
import re

from kernel.activities.manager import KernelActivityManager
from kernel.tools import manager as tools_manager
from tests.base import ROOT, FmaosTestCase

POSTFIXES = ('_atomic', '_long_atomic', '_async', '_non_atomic')
MARK = 'CANON-QUESTION'


class ActivitiesPublicContractTest(FmaosTestCase):
    def test_no_private_access_from_tools_manager(self):
        """Вердикт архитектора по F-21: контракт комнат публичный, приватных вызовов и пометок не осталось."""
        source = inspect.getsource(tools_manager)
        offenders = [(index + 1, line.strip()) for index, line in enumerate(source.splitlines())
                     if re.search(r'activities\._[a-z]', line)]
        self.assertEqual(offenders, [])
        self.assertNotIn(MARK, source)

    def test_room_contract_functions_are_public_with_postfixes(self):
        for name in ('kernel_configure_room_root_atomic', 'kernel_place_message_atomic',
                     'kernel_finish_activity_atomic', 'kernel_delete_room_contents_long_atomic'):
            self.assertTrue(hasattr(KernelActivityManager, name), name)
        for private in ('_configure_room_root_atomic', '_delete_by_harness', '_delete_room_contents_long_atomic'):
            self.assertFalse(hasattr(KernelActivityManager, private), private)

    def test_called_activity_functions_are_public_with_postfix_and_in_glossary(self):
        source = inspect.getsource(tools_manager)
        names = sorted(set(re.findall(r'activities\.(kernel_\w+)\(', source)))
        self.assertTrue(names)
        glossary = pathlib.Path(ROOT, "docs_ru", "dev", "registries", "GLOSSARY.md").read_text(encoding="utf-8")
        for name in names:
            with self.subTest(name=name):
                self.assertTrue(hasattr(KernelActivityManager, name))
                self.assertTrue(name.endswith(POSTFIXES), name)
                self.assertIn(f'`{name}`', glossary)
