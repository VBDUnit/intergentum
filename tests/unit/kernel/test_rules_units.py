# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Unit-тесты частей движка правил, которые проверяются без ядра (записка `design_rules_engine.md`): писатель TOML,
нормализация текста, строковые сканеры встроенных, усечение причин, поиск кода в гейте, лимит узлов парсера."""
import datetime
import math
import re
import time
import tomllib
from unittest import mock

from kernel.lib import text_normalize as tn
from kernel.lib import toml_writer
from kernel.rules import evaluation, gates, parser, reasons
from kernel.rules.builtin import str_
from kernel.rules.errors import AssertionTreeLimitError
from kernel.rules.model import CheckContext, CompositeAssertion, ConstantAssertion, TreeEnvironment
from kernel.rules.schema import AssertionParameter, AssertionSchema
from tests.base import FmaosTestCase


class TomlWriterTest(FmaosTestCase):
    def test_round_trip(self):
        data = {'assert': 'bool.all', 'plain': 'a "quoted" \\ back\nline\ttab\x01', 'n': -7, 'f': 1.5,
                'big': 2 ** 70, 'yes': True, 'when': datetime.datetime(2026, 9, 26, 15, 30, tzinfo=datetime.timezone.utc),
                'list': [1, 'two', [3]], 'mixed': [{'assert': 'a'}, 'b'], 'ключ с пробелом': 'ок',
                'inner': {'assert': 'x', 'deep': {'assert': 'y', 'items': [{'assert': 'z', 'k': 1}]}},
                'inners': [{'assert': 'p', 'inner': {'assert': 'q'}}, {'assert': 'r', 'inners': []}]}
        text = toml_writer.dumps(data)
        self.assertEqual(tomllib.loads(text), data)

    def test_special_floats(self):
        back = tomllib.loads(toml_writer.dumps({'a': math.inf, 'b': -math.inf, 'c': math.nan}))
        self.assertEqual(back['a'], math.inf)
        self.assertEqual(back['b'], -math.inf)
        self.assertTrue(math.isnan(back['c']))

    def test_refuses_what_toml_cannot_hold(self):
        for bad in ({'a': None}, {'a': b'x'}, {1: 'x'}, ['not a table']):
            with self.subTest(bad=bad):
                with self.assertRaises(toml_writer.TomlWriteError):
                    toml_writer.dumps(bad)


class TextNormalizeTest(FmaosTestCase):
    def test_operations(self):
        self.assertEqual(tn.layout_switched('ghbdtn', 'ru'), 'привет')
        self.assertEqual(tn.layout_switched('руддщ', 'en'), 'hello')
        self.assertEqual(tn.brackets_unified('[a]{b}(c)', 'square'), '[a][b][c]')
        self.assertEqual(tn.homoglyphs_unified('соре', 'latin'), 'cope')
        self.assertEqual(tn.homoglyphs_unified('«a» — b…', 'latin'), '"a" - b...')
        self.assertEqual(tn.translated_at_once('аб', (('а', 'б'), ('б', 'в'))), 'бв')
        self.assertEqual(tn.replaced_in_order('аб', (('а', 'б'), ('б', 'в'))), 'вв')
        self.assertEqual(tn.deduped('a  \t\tb""', ' \t"'), 'a \tb"')
        self.assertEqual(tn.trimmed('  x \t', 'leading'), 'x \t')
        self.assertEqual(tn.normalize('  ПРИВЕТ  ', [('trimmed', {}), ('cased', {'mode': 'lower'})]), 'привет')


class StringScannersTest(FmaosTestCase):
    def test_wildcard(self):
        self.assertTrue(str_.wildcard_match('report-2026.txt', 'report-*.t?t'))
        self.assertFalse(str_.wildcard_match('report.txt', 'rep?rt*x'))
        self.assertTrue(str_.wildcard_match('', '*'))
        self.assertTrue(str_.wildcard_match('A.TXT', '*.txt', case_sensitive=False))

    def test_wildcard_has_no_exponential_backtracking(self):
        started = time.perf_counter()
        self.assertFalse(str_.wildcard_match('a' * 20_000, '*a*a*a*a*a*a*a*a*b'))
        self.assertLess(time.perf_counter() - started, 5.0)

    def test_words_split_numbers(self):
        self.assertEqual(str_.words('Привет, мир_1! 2x'), ['Привет', 'мир_1', '2x'])
        self.assertEqual(str_.split_by('a<>b<c', ['<', '<>']), ['a', 'b', 'c'])
        self.assertEqual(str_.split_by('abc', []), ['abc'])
        fragments = str_.numbers_and_text('t-3 x2.5y-z7')
        self.assertEqual(fragments, ['t-', (3, False), ' x', (2.5, True), 'y-z', (7, False)])   # минус после буквы — не знак
        self.assertEqual(str_.numbers_and_text('-3 and +4'), [(-3, False), ' and ', (4, False)])

    def test_number_literal(self):
        self.assertEqual(str_._is_number_literal('-12'), -12)
        self.assertEqual(str_._is_number_literal('3.5e2'), 350.0)
        for bad in ('', ' 1', '1_000', 'inf', 'nan', '1e', '.', '-'):
            with self.subTest(bad=bad):
                self.assertIsNone(str_._is_number_literal(bad))

    def test_repeating_pattern(self):
        self.assertTrue(str_.has_repeating_pattern('xyzxyzxyz', 3, 3, 3, 3))
        self.assertFalse(str_.has_repeating_pattern('xyzxyzxyz', 4, 9, 3, 3))
        self.assertTrue(str_.has_repeating_pattern('aaaa', 4, 4, 1, 1))


class ReasonsTest(FmaosTestCase):
    def _level(self, language='ru'):
        return evaluation.CheckLevel(-1, CheckContext(language=language), evaluation.Budget(100), 'т', None)

    def test_limit_reason_marks_truncation(self):
        level = self._level()
        reason = ['комментарий', 'x' * 500, ['вложенное', 'y' * 500]]
        limited = reasons.limit_reason(reason, 200, level)
        self.assertLessEqual(reasons.reason_size(limited), 400)
        self.assertIn('усечено', limited[-1])
        self.assertIs(reasons.limit_reason(True, 10, level), True)
        self.assertEqual(reasons.limit_reason('коротко', 200, level), 'коротко')

    def test_true_explanation_languages(self):
        self.assertIn('следовательно', reasons.true_explanation(self._level(), 'P', 'a'))
        self.assertIn('therefore', reasons.true_explanation(self._level('en'), 'P', 'a'))


def _uses_nested_closure():
    pattern = re.compile('x')

    def body(argument):
        return pattern.search(argument) is None
    return body


def _helper_with_eval(text):
    return eval(text)                                    # noqa: S307 — гейт обязан найти через ссылку по имени


def _uses_helper(argument):
    return _helper_with_eval(argument) is True


class CodeGateTest(FmaosTestCase):
    def test_finds_regex_and_eval_through_closures_and_helpers(self):
        self.assertTrue(gates.find_code_mechanisms(_uses_nested_closure()))
        self.assertTrue(gates.find_code_mechanisms(_uses_helper))
        self.assertTrue(gates.find_code_mechanisms(lambda s: re.match('a', s)))

    def test_plain_code_is_clean(self):
        self.assertEqual(gates.find_code_mechanisms(lambda s: s.startswith('a'), str_.wildcard_match), ())


class ParserLimitsTest(FmaosTestCase):
    @staticmethod
    def _builder():
        def all_body(argument, inners):
            yield from ()
            return True
        text = {'ru': lambda params: 'все', 'en': lambda params: 'all'}
        view = {'bool.all': CompositeAssertion('bool.all', 'kernel', AssertionSchema((AssertionParameter('inners', 'assertions'),)),
                                               True, 'все', text, all_body),
                'const.true': ConstantAssertion('const.true', 'kernel', AssertionSchema(()), 'истина', True, text)}
        return parser.TreeParser(view, None, None, TreeEnvironment(None, 1024))

    def test_node_limit(self):
        spec = {'assert': 'bool.all', 'inners': [{'assert': 'const.true'}] * 20}
        self.assertEqual(self._builder().parse(spec, 'structure').node_count, 21)
        with mock.patch.object(parser, 'MAX_NODES', 10):
            with self.assertRaises(AssertionTreeLimitError):
                self._builder().parse(spec, 'structure')


class KleeneDecideTest(FmaosTestCase):
    """Таблица решений логики Клини (вердикт к отчёту 1.9, вопросы 2 и 11): None — ответ зависит от сломанного или
    непроверенного."""

    def test_table(self):
        from kernel.rules import kit
        cases = (
            (kit.EACH, 0, 1, 1, 1, 5, False),      # одна ложь решает И, что бы ни сломалось
            (kit.EACH, 0, 2, 0, 1, 0, None),       # все верны, одна сломана — решает ошибка
            (kit.EACH, 0, 2, 0, 0, 0, True),
            (kit.NONE, 0, 1, 0, 1, 3, False),
            (kit.NONE, 0, 0, 2, 1, 0, None),
            (kit.AT_LEAST, 1, 1, 0, 3, 3, True),   # ИЛИ: одной истины хватает
            (kit.AT_LEAST, 2, 0, 3, 1, 0, False),  # даже со сломанной не набрать двух
            (kit.AT_LEAST, 2, 1, 1, 1, 0, None),
            (kit.AT_MOST, 1, 2, 0, 0, 4, False),
            (kit.AT_MOST, 1, 0, 3, 1, 0, True),    # даже если сломанная верна — не больше одной
            (kit.AT_MOST, 1, 1, 0, 1, 0, None),
        )
        for mode, n, passed, failed, broken, remaining, expected in cases:
            with self.subTest(mode=mode, passed=passed, failed=failed, broken=broken, remaining=remaining):
                self.assertIs(kit.decide(mode, n, passed, failed, broken, remaining), expected)
