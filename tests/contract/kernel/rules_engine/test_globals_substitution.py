# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.9 §3 п.5: `{{global.*}}` — живьём в ПАРАМЕТРАХ узла, никогда в проверяемых данных (концепт 042
«Глобальные переменные»; арх 042 §6; записка §2.3).

Шаблон помечается один раз при загрузке и резолвится актом чтения глобальной при КАЖДОЙ проверке: изменил
переменную — следующая проверка видит новое. Переменной нет — исключение проверки, не ложь. Строка `{{…}}`
внутри аргумента остаётся как есть.
"""
from kernel.rules import AssertionCheckError
from tests.contract.kernel.rules_engine._support import RulesContractCase


class GlobalsSubstitutionTest(RulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()
        self.set_global('working_dir', '/home/user/work')

    def set_global(self, name, value):
        self.kernel.acts.kernel_get_act_atomic('global.var.set').run(name, value)

    def test_parameter_is_substituted_live(self):
        tree = self.parse(self.kernel, {'assert': 'str.starts_with', 'prefix': '{{global.working_dir}}'})
        self.assertIs(tree.check('/home/user/work/a.txt'), True)
        self.set_global('working_dir', '/srv/data')
        self.assertIsNot(tree.check('/home/user/work/a.txt'), True)     # без кеша между проверками
        self.assertIs(tree.check('/srv/data/a.txt'), True)

    def test_placeholder_inside_text(self):
        tree = self.parse(self.kernel, {'assert': 'str.starts_with', 'prefix': '{{global.working_dir}}/notes'})
        self.assertIs(tree.check('/home/user/work/notes/1.md'), True)

    def test_whole_placeholder_keeps_the_value_type(self):
        self.set_global('limit', 5)
        tree = self.parse(self.kernel, {'assert': 'num.less_or_equal', 'value': '{{global.limit}}'})
        self.assertIs(tree.check(5), True)
        self.assertIsNot(tree.check(6), True)

    def test_placeholders_inside_list_parameters(self):
        self.set_global('ext', 'md')
        tree = self.parse(self.kernel, {'assert': 'str.suffix_from_last_in', 'marker': '.',
                                        'values': ['txt', '{{global.ext}}']})
        self.assertIs(tree.check('a.md'), True)

    def test_data_is_never_substituted(self):
        self.set_global('api_token', 'SECRET')
        tree = self.parse(self.kernel, {'assert': 'str.value_in', 'values': ['{{global.api_token}}']})
        self.assertIsNot(tree.check('{{global.api_token}}'), True)
        self.assertIs(tree.check('SECRET'), True)
        reason = tree.check('{{global.api_token}}')
        self.assertIn('{{global.api_token}}', repr(reason))

    def test_missing_variable_is_an_error_not_a_failure(self):
        tree = self.parse(self.kernel, {'assert': 'str.starts_with', 'prefix': '{{global.nowhere}}'})
        with self.assertRaises(AssertionCheckError) as caught:
            tree.check('x')
        self.assertIn('nowhere', str(caught.exception))

    def test_live_parameter_is_validated_at_check_time(self):
        self.set_global('prefix_number', 42)
        tree = self.parse(self.kernel, {'assert': 'str.starts_with', 'prefix': '{{global.prefix_number}}'})
        self.assertEqual(tree.issues, ())
        with self.assertRaises(AssertionCheckError):
            tree.check('42abc')                                  # после подстановки вид параметра не тот
