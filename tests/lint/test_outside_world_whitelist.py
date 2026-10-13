# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 6.3 (вердикты 1.5, 8.3; арх 041 правило 1): белый список «мимо актов» — поимённо, файл и функция;
контрольная сумма списка пересчитывается руками, строка без пересчёта — красный; каждая строка указывает на
существующую функцию, и строка правила внешней среды действительно что-то пропускает (мёртвых строк нет)."""
import ast
import os
import unittest

from tests.base import ROOT
from tools.lint import outside_world_whitelist as whitelist
from tools.lint import rules_imports


class OutsideWorldWhitelistTest(unittest.TestCase):
    def test_checksum_is_recomputed_by_hand(self):
        self.assertEqual(whitelist.checksum(), whitelist.CHECKSUM,
                         'строки белого списка изменились, а контрольная сумма — нет: пересчитай руками (шапка файла)')

    def test_registry_carries_the_same_checksum(self):
        path = os.path.join(ROOT, 'docs_ru', 'dev', 'registries', 'OUTSIDE_WORLD_WHITELIST.md')
        with open(path, encoding='utf-8') as handle:
            self.assertIn(whitelist.CHECKSUM, handle.read())

    def test_every_row_names_an_existing_function_and_is_used(self):
        for path, function, _why, _source in whitelist.WHITELIST:
            with self.subTest(row=f'{path}::{function}'):
                with open(os.path.join(ROOT, path), encoding='utf-8') as handle:
                    tree = ast.parse(handle.read())
                if function == '*':
                    continue
                names = {name for _start, _end, name in rules_imports.function_spans(tree)} | {'<module>'}
                self.assertIn(function, names, 'строка указывает на функцию, которой нет')
                if not path.startswith('kernel/'):
                    continue                                   # слой примитивов сверяет своё правило
                unit = type('Unit', (), {'rel': path, 'tree': tree})()
                saved = whitelist.WHITELIST
                try:
                    whitelist.WHITELIST = tuple(row for row in saved if row[:2] != (path, function))
                    hits = [v for v in rules_imports._check_outside_world(unit)
                            if rules_imports.owner_of(rules_imports.function_spans(tree), v.line) == function]
                finally:
                    whitelist.WHITELIST = saved
                self.assertTrue(hits, 'строка ничего не пропускает — мёртвая, снять')
