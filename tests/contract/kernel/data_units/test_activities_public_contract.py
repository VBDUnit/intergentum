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
    def test_no_private_registry_access_from_tools_manager(self):
        lines = inspect.getsource(tools_manager).splitlines()
        offenders = []
        for index, line in enumerate(lines):
            if re.search(r'activities\._[a-z]', line) and MARK not in line and MARK not in lines[index - 1]:
                offenders.append((index + 1, line.strip()))
        self.assertEqual(offenders, [])
        self.assertNotIn('_activities._registry', inspect.getsource(tools_manager))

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
