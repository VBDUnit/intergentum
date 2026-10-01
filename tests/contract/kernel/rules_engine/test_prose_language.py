# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проза утверждений — одна цепочка языка (второе ревью, R-17; приложение к ТЗ 1.10 §7): язык разрешается один
раз на границе (дерево / контекст проверки) — без языка это язык системы; у узлов и утверждений умолчания нет.
Порог медленной синхронной проверки работает (S-16): часы движка — дверь ядра, не `None`."""
from kernel.atomic import sync_handler_scope
from kernel.rules import AssertionParameter
from tests.contract.kernel.rules_engine._support import RulesContractCase, phrase

SPEC = {'assert': 'str.contains', 'fragment': 'x'}


class ProseLanguageTest(RulesContractCase):
    def test_tree_prose_without_language_is_the_system_language(self):
        kernel = self.make_rules_kernel(kernel_language='ru')
        tree = self.parse(kernel, SPEC)
        self.assertEqual(tree.prose(), tree.prose('ru'))
        self.assertNotEqual(tree.prose(), tree.prose('en'))

    def test_tree_prose_without_language_in_an_english_system(self):
        kernel = self.make_rules_kernel(kernel_language='en')
        self.assertEqual(self.parse(kernel, SPEC).prose(), self.parse(kernel, SPEC).prose('en'))

    def test_nodes_and_assertions_require_the_language(self):
        kernel = self.make_rules_kernel(kernel_language='ru')
        tree = self.parse(kernel, SPEC)
        with self.assertRaises(TypeError):
            tree.root.prose()
        with self.assertRaises(TypeError):
            tree.root.assertion.prose({})

    def test_missing_language_falls_back_with_one_warning(self):
        kernel = self.make_rules_kernel(kernel_language='ru')
        self.register(kernel, 'test.only_en', lambda argument, value: True, (AssertionParameter('value', 'value'),),
                      prose={'ru': phrase('только по-русски'), 'en': phrase('english only')})
        tree = self.parse(kernel, {'assert': 'test.only_en', 'value': 1})
        self.assertIn('english', tree.prose('en'))
        text = tree.prose('de')
        self.assertIn('english', text, 'языка нет — английский')
        tree.prose('de')
        warned = [n for n in kernel.notifications.ring_snapshot() if n.code == 'rules.prose_language_missing']
        self.assertEqual(len(warned), 1, 'предупреждение — раз на пару «утверждение — язык»')


class SlowSyncCheckTest(RulesContractCase):
    def test_slow_sync_check_warns_when_the_threshold_is_set(self):
        kernel = self.make_rules_kernel(rules_sync_check_warning=1e-9)
        tree = self.parse(kernel, SPEC)
        with sync_handler_scope('probe'):
            self.assertIs(tree.check('xyz'), True)
        warned = [n for n in kernel.notifications.ring_snapshot() if n.code == 'rules.slow_sync_check']
        self.assertEqual(len(warned), 1)
