# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.9 §3 п.2–3: три исхода и идентичность `is True`; причины, `reason_depth`, бюджет размера (концепт 042
«Результат», «Проброс причины»; арх 042 §5, §7; записка §3–§4).

`True` → пройдено; любое иное значение — провал, значение — причина; исключение — третий исход, пролетает к
вызывающему. Причины составных — список: собственный комментарий, затем причины вложенных; вложенное, чья
ИСТИНА вызвала провал, — строкой «…верно, следовательно, проверяемое утверждение ложно». Глубина ограничивает
вертикаль, предельный размер — горизонталь; результат (пройдено / провал / исключение) не зависит от режима
объяснений.
"""
from kernel.rules import CheckContext, NOT_PROVIDED
from tests.contract.kernel.rules_engine._support import RulesContractCase


class Boom(Exception):
    pass


def _returns(argument):
    return argument


def _raises(argument):
    raise Boom(f'тело упало на {argument!r}')



class ThreeOutcomesTest(RulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()
        self.register(self.kernel, 'test.returns', _returns)
        self.register(self.kernel, 'test.raises', _raises)

    def test_only_identity_true_passes(self):
        self.assertIs(self.check(self.kernel, {'assert': 'test.returns'}, True), True)

    def test_anything_else_is_a_failure_carrying_the_value(self):
        for value in (False, 1, 1.0, 'ok', 'true', [True], {'ok': True}, None, 0):
            with self.subTest(value=value):
                result = self.check(self.kernel, {'assert': 'test.returns'}, value)
                self.assertIsNot(result, True)
                self.assertEqual(result, value)          # значение — и есть причина

    def test_one_is_not_true(self):
        result = self.check(self.kernel, {'assert': 'test.returns'}, 1)
        self.assertIsNot(result, True)
        self.assertEqual(result, 1)

    def test_exception_is_the_third_outcome(self):
        with self.assertRaises(Boom):
            self.check(self.kernel, {'assert': 'test.raises'}, 'x')

    def test_exception_is_not_swallowed_by_negation(self):
        with self.assertRaises(Boom):
            self.check(self.kernel, {'assert': '[не]test.raises'}, 'x')

    def test_exception_is_not_swallowed_by_combinators(self):
        for spec in ({'assert': 'bool.all', 'inners': [{'assert': 'const.false'}, {'assert': 'test.raises'}]},
                     {'assert': 'bool.at_least_n', 'n': 1, 'inners': [{'assert': 'const.true'},
                                                                        {'assert': 'test.raises'}]},
                     {'assert': 'bool.none', 'inners': [{'assert': 'const.true'}, {'assert': 'test.raises'}]}):
            with self.subTest(spec=spec['assert']):
                with self.assertRaises(Boom):
                    self.check(self.kernel, spec, 'x')

    def test_result_does_not_depend_on_reason_mode(self):
        spec = {'assert': 'bool.all', 'inners': [{'assert': 'const.false'}, {'assert': 'test.raises'}]}
        for depth in (-1, 0, 1, 5):
            with self.subTest(reason_depth=depth):
                with self.assertRaises(Boom):
                    self.check(self.kernel, spec, 'x', CheckContext(reason_depth=depth))

    def test_argument_can_be_omitted(self):
        tree = self.parse(self.kernel, {'assert': 'any.is_provided'})
        self.assertIsNot(tree.check(), True)
        self.assertIs(tree.check(NOT_PROVIDED) is True, False)
        self.assertIs(tree.check(None), True)                    # None — переданное значение


class ReasonsTest(RulesContractCase):
    def setUp(self):
        super().setUp()
        self.kernel = self.make_rules_kernel()
        self.register(self.kernel, 'test.returns', _returns)

    def test_failed_nested_reason_is_propagated_with_own_comment(self):
        result = self.check(self.kernel, {'assert': 'bool.all', 'inners': [
            {'assert': 'test.returns'}, {'assert': 'const.true'}]}, 'причина-лист')
        self.assertIsInstance(result, list)
        self.assertIsInstance(result[0], str)                    # собственный комментарий составного
        self.assertIn('причина-лист', result[1:])

    def test_several_failed_nested_reasons_are_all_listed(self):
        result = self.check(self.kernel, {'assert': 'bool.all', 'inners': [
            {'assert': 'test.returns'}, {'assert': 'test.returns'}, {'assert': 'const.true'}]}, 'p')
        self.assertEqual(result[1:].count('p'), 2)

    def test_true_nested_that_causes_failure_becomes_an_explanation(self):
        result = self.check(self.kernel, {'assert': '[не]const.true'}, 'x')
        self.assertIsInstance(result, str)
        self.assertIn('верно', result)
        self.assertIn('следовательно', result)

    def test_english_explanations_on_request(self):
        result = self.check(self.kernel, {'assert': '[не]const.true'}, 'x', CheckContext(language='en'))
        self.assertIn('therefore', result)

    def test_depth_zero_builds_no_reasons(self):
        result = self.check(self.kernel, {'assert': 'bool.all', 'inners': [{'assert': 'test.returns'}]}, 'p',
                            CheckContext(reason_depth=0))
        self.assertIs(result, False)

    def test_depth_one_keeps_only_the_top_comment(self):
        result = self.check(self.kernel, {'assert': 'bool.all', 'inners': [{'assert': 'test.returns'}]}, 'p',
                            CheckContext(reason_depth=1))
        self.assertIsInstance(result, list)
        self.assertNotIn('p', result)                            # вложенный уровень причин не строил
        self.assertIn(False, result)

    def test_depth_is_decreased_per_level(self):
        spec = {'assert': 'bool.all', 'inners': [{'assert': 'bool.all', 'inners': [{'assert': 'test.returns'}]}]}
        deep = self.check(self.kernel, spec, 'p', CheckContext(reason_depth=3))
        self.assertIn('p', deep[1])
        shallow = self.check(self.kernel, spec, 'p', CheckContext(reason_depth=2))
        self.assertNotIn('p', shallow[1])

    def test_mass_assertion_respects_the_size_budget(self):
        values = ['bad'] * 50_000
        result = self.check(self.kernel, {'assert': 'list.each', 'inner': {'assert': 'test.returns'}}, values,
                            CheckContext(max_reason_bytes=2048))
        text = repr(result)
        self.assertLess(len(text.encode('utf-8')), 8192)
        self.assertIn('усечено', text)

    def test_every_reachable_node_is_evaluated_whatever_the_reason_mode(self):
        seen = []

        def spy(argument):
            seen.append(argument)
            return argument > 0
        self.register(self.kernel, 'test.spy', spy)
        for depth in (0, -1):
            for quantifier in ({'assert': 'list.each'}, {'assert': 'list.at_least_n', 'n': 1},
                               {'assert': 'list.none'}):
                with self.subTest(reason_depth=depth, quantifier=quantifier['assert']):
                    seen.clear()
                    spec = dict(quantifier, inner={'assert': 'test.spy'})
                    self.check(self.kernel, spec, [1, -1, 2, -2, 3], CheckContext(reason_depth=depth))
                    self.assertEqual(seen, [1, -1, 2, -2, 3])     # без обрыва перебора (записка, факт 5)

    def test_reason_is_truncated_with_a_marker(self):
        long_reason = 'x' * 200_000
        result = self.check(self.kernel, {'assert': 'test.returns'}, long_reason, CheckContext(max_reason_bytes=1024))
        self.assertLessEqual(len(repr(result).encode('utf-8')), 4096)
        self.assertIn('усечено', repr(result))
