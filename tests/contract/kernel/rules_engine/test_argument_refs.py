# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ссылка «параметр = другой аргумент» (концепт 042 «Аргументы»; TODO арх 042 §8; вердикт архитектора к отчёту
1.9, вопрос 6: синтаксис `{ ref = "имя" }`).

Параметр-значение можно заменить таблицей `{ ref = "имя" }`: при проверке движок берёт значение из КОРНЕВОГО
аргумента-словаря по этому имени (аргументы тула — словарь «имя → значение»). Так аргументы сравниваются между
собой: «начало меньше конца». Нет такого аргумента или корень не словарь — ошибка проверки, не ложь. Проверка
вида параметра — после подстановки. Сохраняется ссылкой.
"""
from kernel.rules import AssertionCheckError, AssertionReferenceError
from tests.contract.kernel.rules_engine._support import RulesContractCase

START_BEFORE_END = {'assert': 'dict.value_asserts', 'key': 'start',
                    'inner': {'assert': 'num.less_than', 'value': {'ref': 'end'}}}


class ArgumentRefsTest(RulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()

    def test_arguments_are_compared_with_each_other(self):
        tree = self.parse(self.kernel, START_BEFORE_END)
        self.assertEqual(tree.issues, ())
        self.assertIs(tree.check({'start': 1, 'end': 5}), True)
        self.assertIsNot(tree.check({'start': 7, 'end': 5}), True)

    def test_missing_argument_is_an_error_not_a_failure(self):
        tree = self.parse(self.kernel, START_BEFORE_END)
        with self.assertRaises(AssertionReferenceError) as caught:
            tree.check({'start': 1})
        self.assertIn('end', str(caught.exception))
        self.assertTrue(issubclass(AssertionReferenceError, AssertionCheckError))

    def test_root_argument_must_be_a_dictionary(self):
        tree = self.parse(self.kernel, {'assert': 'num.less_than', 'value': {'ref': 'end'}})
        with self.assertRaises(AssertionReferenceError):
            tree.check(3)

    def test_kind_is_checked_after_substitution(self):
        tree = self.parse(self.kernel, START_BEFORE_END)
        with self.assertRaises(AssertionReferenceError):
            tree.check({'start': 1, 'end': 'пять'})

    def test_reference_in_a_string_parameter(self):
        tree = self.parse(self.kernel, {'assert': 'dict.value_asserts', 'key': 'path', 'inner': {
            'assert': 'str.starts_with', 'prefix': {'ref': 'root'}}})
        self.assertIs(tree.check({'path': '/srv/data/a', 'root': '/srv/data'}), True)
        self.assertIsNot(tree.check({'path': '/tmp/a', 'root': '/srv/data'}), True)

    def test_reference_is_saved_as_a_reference(self):
        rules = self.kernel.rules
        tree = self.parse(self.kernel, START_BEFORE_END)
        structure = rules.kernel_serialize_assertion_tree_non_atomic(tree, format='structure')
        self.assertEqual(structure['inner']['value'], {'ref': 'end'})
        text = rules.kernel_serialize_assertion_tree_non_atomic(tree, format='toml')
        again = rules.kernel_parse_assertion_tree_non_atomic(text, format='toml')
        self.assertIs(again.check({'start': 1, 'end': 5}), True)

    def test_reference_prose_names_the_argument(self):
        tree = self.parse(self.kernel, START_BEFORE_END)
        self.assertIn('end', tree.prose('ru'))
        self.assertIn('аргумент', tree.prose('ru'))
        self.assertIn('argument', tree.prose('en'))

    def test_malformed_reference_is_a_parameters_stub(self):
        for value in ({'ref': 5}, {'ref': 'end', 'extra': 1}, {'ref': ''}):
            with self.subTest(value=value):
                tree = self.parse(self.kernel, {'assert': 'num.less_than', 'value': value})
                self.assertEqual([issue.stage for issue in tree.issues], ['parameters'])
