# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.9 §1 «golden-деревья»: эталонные деревья `tests/golden/rules_engine/<имя>.toml` и их ожидания
`<имя>.expect.toml` — каноническая сериализация (нормализация `[не]`, выписанные умолчания), прозы ru/en и
исходы проверок на наборе аргументов (записка §6).

Эталон — данные: расхождение кода с эталоном — в отчёт захода, не правка эталона (tests/golden/README.md).
"""
import os
import tomllib

from kernel.rules import CheckContext
from tests.contract.kernel.rules_engine._support import RulesContractCase

TREES = ('tool_rights_path', 'schedule_1530', 'nested_negations', 'numbers_in_text', 'words_and_normalizers')


class GoldenTreesTest(RulesContractCase):
    def _load(self, name):
        with open(self.golden_path(f'rules_engine/{name}.toml'), encoding='utf-8') as handle:
            source = handle.read()
        with open(self.golden_path(f'rules_engine/{name}.expect.toml'), 'rb') as handle:
            expect = tomllib.load(handle)
        return source, expect

    def test_golden_trees(self):
        kernel = self.make_rules_kernel()
        rules = kernel.rules
        for name in TREES:
            with self.subTest(tree=name):
                source, expect = self._load(name)
                for variable, value in expect.get('globals', {}).items():
                    kernel.acts.kernel_get_act_atomic('global.var.set').run(variable, value)
                tree = rules.kernel_parse_assertion_tree_non_atomic(source, format='toml', strict=True)
                self.assertEqual(rules.kernel_serialize_assertion_tree_non_atomic(tree, format='toml'),
                                 expect['canonical'])
                self.assertEqual(tree.prose_ru(), expect['prose_ru'])
                self.assertEqual(tree.prose_en(), expect['prose_en'])
                self.assertEqual(tree.node_count, expect['node_count'])
                for check in expect['checks']:
                    context = CheckContext(now=check.get('now'))
                    result = tree.check(check['argument'], context)
                    self.assertEqual(result is True, check['passes'], f'{name}: {check!r} → {result!r}')

    def test_every_golden_tree_is_listed(self):
        folder = os.path.dirname(self.golden_path('rules_engine/tool_rights_path.toml'))
        found = {entry[:-5] for entry in os.listdir(folder) if entry.endswith('.toml') and '.expect' not in entry}
        self.assertEqual(found, set(TREES))
