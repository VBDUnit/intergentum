# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.9 §3 п.4: загрузка деревьев — стадии ошибок, заглушки, лимиты; нормализация `[не]`; TOML туда и
обратно; проза дерева (концепт 042 «Сохранение и загрузка», «[не]»; арх 042 §4; записка §5–§6).

Ошибка узла на стадиях «структура / имя / параметры» → узел-заглушка `error.missing_assertion`, дерево
загружается, заглушка при проверке ВСЕГДА бросает исключение (и под `bool.not` тоже); `strict=True` вместо
заглушек бросает ошибку загрузки со всеми находками. Превышение глубины 256 — ошибка загрузки. Отрицание
существует только в канонической форме `bool.not`, двойные схлопнуты. Заглушка сохраняется исходной структурой.
"""
import tomllib

from kernel.rules import AssertionStubError, AssertionTreeLimitError, AssertionTreeLoadError, CheckContext
from tests.contract.kernel.rules_engine._support import RulesContractCase


def _nested(depth):
    spec = {'assert': 'const.true'}
    for _ in range(depth - 1):
        spec = {'assert': 'bool.all', 'inners': [spec]}
    return spec


class LoadingStagesTest(RulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()

    def _one_issue(self, spec):
        tree = self.parse(self.kernel, spec)
        self.assertEqual(len(tree.issues), 1, tree.issues)
        return tree, tree.issues[0]

    def test_structure_stage(self):
        for spec in ('не таблица', 42, ['a'], {'no_assert': 'x'}, {'assert': 42}, {'assert': 'const.true', 7: 'x'}):
            with self.subTest(spec=spec):
                tree, issue = self._one_issue(spec)
                self.assertEqual(issue.stage, 'structure')
                with self.assertRaises(AssertionStubError):
                    tree.check('x')

    def test_name_stage(self):
        tree, issue = self._one_issue({'assert': 'nomodule.nothing', 'x': 1})
        self.assertEqual(issue.stage, 'name')
        self.assertIn('nomodule.nothing', issue.message)
        with self.assertRaises(AssertionStubError) as caught:
            tree.check('x')
        self.assertIn('nomodule.nothing', str(caught.exception))

    def test_parameters_stage(self):
        for spec in ({'assert': 'str.starts_with'},                                    # нет обязательного
                     {'assert': 'str.starts_with', 'prefix': 'a', 'bogus': 1},         # неизвестный
                     {'assert': 'str.starts_with', 'prefix': 5},                       # не тот вид
                     {'assert': 'str.norm.cased', 'mode': 'sideways', 'inner': 'const.true'},   # не из выбора
                     {'assert': 'bool.all', 'inners': {'assert': 'const.true'}},       # variadic — не список
                     {'assert': 'list.each', 'inner': 5}):                             # узел — не узел
            with self.subTest(spec=spec):
                tree, issue = self._one_issue(spec)
                self.assertEqual(issue.stage, 'parameters')
                with self.assertRaises(AssertionStubError):
                    tree.check('x')

    def test_only_the_broken_node_becomes_a_stub(self):
        tree = self.parse(self.kernel, {'assert': 'bool.all', 'inners': [
            {'assert': 'const.true'}, {'assert': 'nomodule.x'}]})
        self.assertEqual([issue.path for issue in tree.issues], [('inners', 1)])
        self.assertEqual(tree.root.assertion.name, 'bool.all')

    def test_stub_raises_under_negation_too(self):
        tree = self.parse(self.kernel, {'assert': '[не]nomodule.x'})
        with self.assertRaises(AssertionStubError):
            tree.check('x')

    def test_strict_mode_raises_with_all_findings(self):
        with self.assertRaises(AssertionTreeLoadError) as caught:
            self.parse(self.kernel, {'assert': 'bool.all', 'inners': [
                {'assert': 'nomodule.x'}, {'assert': 'str.starts_with'}]}, strict=True)
        stages = sorted(issue.stage for issue in caught.exception.issues)
        self.assertEqual(stages, ['name', 'parameters'])

    def test_stub_loading_is_reported(self):
        self.parse(self.kernel, {'assert': 'nomodule.x'})
        codes = [n.code for n in self.notifications(self.kernel)]
        self.assertIn('rules.tree_stubbed', codes)

    def test_depth_limit(self):
        tree = self.parse(self.kernel, _nested(256))
        self.assertEqual(tree.depth, 256)
        self.assertIs(tree.check('x'), True)
        with self.assertRaises(AssertionTreeLimitError):
            self.parse(self.kernel, _nested(257))

    def test_absurd_depth_is_a_limit_error_not_a_crash(self):
        with self.assertRaises(AssertionTreeLimitError):
            self.parse(self.kernel, _nested(50_000))

    def test_tree_caches(self):
        tree = self.parse(self.kernel, {'assert': 'bool.all', 'inners': [
            {'assert': 'const.true'}, {'assert': 'str.contains', 'fragment': 'a'}]}, name='права тула')
        self.assertEqual(tree.node_count, 3)
        self.assertEqual(tree.depth, 2)
        self.assertEqual(tree.name, 'права тула')
        self.assertTrue(tree.is_sync_allowed)
        self.assertFalse(tree.has_async_nodes)


class NegationTest(RulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()

    def test_sugar_becomes_bool_not(self):
        tree = self.parse(self.kernel, {'assert': '[не]str.contains', 'fragment': '..'})
        self.assertEqual(tree.root.assertion.name, 'bool.not')
        self.assertEqual(tree.root.params['inner'].assertion.name, 'str.contains')
        self.assertIs(tree.check('safe/path'), True)
        self.assertIsNot(tree.check('../etc'), True)

    def test_english_sugar(self):
        tree = self.parse(self.kernel, {'assert': '[not]str.contains', 'fragment': '..'})
        self.assertEqual(tree.root.assertion.name, 'bool.not')

    def test_double_negation_collapses(self):
        for spec in ({'assert': '[не][не]str.contains', 'fragment': 'a'},
                     {'assert': 'bool.not', 'inner': {'assert': '[не]str.contains', 'fragment': 'a'}},
                     {'assert': 'bool.not', 'inner': {'assert': 'bool.not', 'inner': {
                         'assert': 'str.contains', 'fragment': 'a'}}}):
            with self.subTest(spec=spec):
                tree = self.parse(self.kernel, spec)
                self.assertEqual(tree.root.assertion.name, 'str.contains')
                self.assertEqual(tree.node_count, 1)

    def test_triple_negation_is_one(self):
        tree = self.parse(self.kernel, {'assert': '[не][не][не]str.contains', 'fragment': 'a'})
        self.assertEqual(tree.root.assertion.name, 'bool.not')
        self.assertEqual(tree.node_count, 2)

    def test_negation_prose(self):
        tree = self.parse(self.kernel, {'assert': '[не]str.contains', 'fragment': '..'})
        self.assertIn('неверно, что', tree.prose('ru'))
        self.assertIn('..', tree.prose('ru'))
        self.assertIn('not true that', tree.prose('en'))


class TomlTest(RulesContractCase):
    SOURCE = '''
assert = "bool.all"

[[inners]]
assert = "str.starts_with"
prefix = "/home/user/work"

[[inners]]
assert = "[не]str.contains"
fragment = ".."

[[inners]]
assert = "str.suffix_from_last_in"
marker = "."
values = ["txt", "md"]
case_sensitive = false
'''

    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()

    def test_toml_text_loads(self):
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic(self.SOURCE, format='toml')
        self.assertEqual(tree.issues, ())
        self.assertIs(tree.check('/home/user/work/notes.MD'), True)
        self.assertIsNot(tree.check('/home/user/work/../x.md'), True)
        self.assertIsNot(tree.check('/home/user/work/x.exe'), True)

    def test_broken_toml_is_a_structure_stub(self):
        tree = self.kernel.rules.kernel_parse_assertion_tree_non_atomic('assert = "bool.all', format='toml')
        self.assertEqual([issue.stage for issue in tree.issues], ['structure'])
        with self.assertRaises(AssertionStubError):
            tree.check('x')

    def test_serialization_round_trip(self):
        rules = self.kernel.rules
        tree = rules.kernel_parse_assertion_tree_non_atomic(self.SOURCE, format='toml')
        text = rules.kernel_serialize_assertion_tree_non_atomic(tree, format='toml')
        again = rules.kernel_parse_assertion_tree_non_atomic(text, format='toml')
        self.assertEqual(rules.kernel_serialize_assertion_tree_non_atomic(again, format='toml'), text)
        structure = tomllib.loads(text)
        self.assertEqual(structure['inners'][1]['assert'], 'bool.not')     # каноническая форма
        self.assertEqual(structure['inners'][0]['case_sensitive'], True)   # умолчания выписаны

    def test_structure_round_trip(self):
        rules = self.kernel.rules
        tree = rules.kernel_parse_assertion_tree_non_atomic(self.SOURCE, format='toml')
        structure = rules.kernel_serialize_assertion_tree_non_atomic(tree, format='structure')
        again = rules.kernel_parse_assertion_tree_non_atomic(structure, format='structure')
        self.assertEqual(rules.kernel_serialize_assertion_tree_non_atomic(again, format='structure'), structure)

    def test_stub_is_saved_as_its_original_structure(self):
        rules = self.kernel.rules
        original = {'assert': 'bool.all', 'inners': [{'assert': 'nomodule.check', 'limit': 3, 'mode': 'x'}]}
        tree = rules.kernel_parse_assertion_tree_non_atomic(original, format='structure')
        saved = rules.kernel_serialize_assertion_tree_non_atomic(tree, format='structure')
        self.assertEqual(saved['inners'][0], {'assert': 'nomodule.check', 'limit': 3, 'mode': 'x'})

    def test_live_parameter_is_saved_as_the_template(self):
        rules = self.kernel.rules
        tree = rules.kernel_parse_assertion_tree_non_atomic(
            {'assert': 'str.starts_with', 'prefix': '{{global.working_dir}}/'}, format='structure')
        saved = rules.kernel_serialize_assertion_tree_non_atomic(tree, format='structure')
        self.assertEqual(saved['prefix'], '{{global.working_dir}}/')

    def test_bytes_parameters_accept_hex(self):
        tree = self.parse(self.kernel, {'assert': 'bytes.starts_with', 'sequence': '89 50 4e 47'})
        self.assertIs(tree.check(b'\x89PNG\r\n'), True)
        saved = self.kernel.rules.kernel_serialize_assertion_tree_non_atomic(tree, format='structure')
        self.assertEqual(tomllib.loads(self.kernel.rules.kernel_serialize_assertion_tree_non_atomic(
            tree, format='toml'))['sequence'], saved['sequence'])

    def test_unknown_format_is_refused(self):
        with self.assertRaises(ValueError):
            self.kernel.rules.kernel_parse_assertion_tree_non_atomic('{}', format='yaml-ish')


class ProseTest(RulesContractCase):
    def test_tree_prose_is_assembled_recursively(self):
        kernel = self.make_rules_kernel()
        tree = self.parse(kernel, {'assert': 'bool.all', 'inners': [
            {'assert': 'str.starts_with', 'prefix': '/home/user/work'},
            {'assert': 'str.suffix_from_last_in', 'marker': '.', 'values': ['txt', 'md']}]})
        ru, en = tree.prose('ru'), tree.prose('en')
        for text in (ru, en):
            self.assertIn('/home/user/work', text)
            self.assertIn('txt', text)
            self.assertNotIn('str.starts_with', text)            # фраза, а не сигнатура
        self.assertNotEqual(ru, en)

    def test_every_builtin_has_prose_in_ru_and_en(self):
        kernel = self.make_rules_kernel()
        for assertion in kernel.rules.kernel_get_assertions_atomic():
            with self.subTest(name=assertion.name):
                self.assertTrue(callable(assertion.proses['ru']))
                self.assertTrue(callable(assertion.proses['en']))

    def test_reason_depth_context_is_immutable(self):
        context = CheckContext(reason_depth=3)
        with self.assertRaises(AttributeError):
            context.reason_depth = 4
