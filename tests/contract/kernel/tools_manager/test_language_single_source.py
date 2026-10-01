# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Язык системы — один источник (ревизия 1.1–1.10, этап 10, F-23–F-25; приложение к ТЗ 1.10 §7; арх 044 §2;
арх 042 §3): константы языков, выбор текста из словаря языков с одной цепочкой отката и общие гейты имени и
словаря языков живут в `kernel/language.py` и `kernel/lib/names.py`; компоненты их зовут."""
from kernel import language
from kernel.lib import names
from kernel.rules import engine as rules_engine
from kernel.rules import gates as rules_gates
from kernel.rules import model as rules_model
from kernel.rules.errors import AssertionRegistrationError
from kernel.tools import gates as tools_gates
from kernel.tools import model as tools_model
from kernel.tools import texts
from kernel.tools.errors import ToolRegistrationError
from tests.contract.kernel.tools_manager._support import ToolsContractCase, as_module

BANK = {'ru': 'рус', 'en': 'eng'}
RU_ONLY = {'ru': 'рус'}


class LanguageConstantsTest(ToolsContractCase):
    def test_constants_defined_once(self):
        self.assertIs(rules_model.DEFAULT_LANGUAGE, language.DEFAULT_LANGUAGE)
        self.assertIs(rules_model.REQUIRED_LANGUAGES, language.REQUIRED_LANGUAGES)
        self.assertIs(rules_engine.REQUIRED_LANGUAGES, language.REQUIRED_LANGUAGES)
        for module in (rules_model, rules_engine):
            source = __import__('inspect').getsource(module)
            self.assertNotIn("DEFAULT_LANGUAGE = '", source)
            self.assertNotIn("REQUIRED_LANGUAGES = (", source)


class PickTextTest(ToolsContractCase):
    def test_single_fallback_chain(self):
        pick = language.pick_text
        self.assertEqual(pick(BANK, 'ru'), 'рус')
        self.assertEqual(pick(BANK, 'de', 'ru'), 'рус')          # нет языка → язык системы
        self.assertEqual(pick(BANK, 'de'), 'eng')                # нет и его → английский
        self.assertEqual(pick(RU_ONLY, 'de'), 'рус')             # нет английского → первый имеющийся
        self.assertEqual(pick(RU_ONLY, 'de', 'fr'), 'рус')
        self.assertIsNone(pick({}, 'de'))
        self.assertEqual(pick(BANK, None, 'ru'), 'рус')          # язык не задан — язык системы

    def test_three_consumers_agree(self):
        for bank in (BANK, RU_ONLY):
            for wanted in ('ru', 'en', 'de'):
                expected = language.pick_text(bank, wanted, 'ru')
                self.assertEqual(texts.pick(bank, wanted), language.pick_text(bank, wanted))
                self.assertEqual(tools_model.describe(bank, wanted, lambda: 'ru'), expected)
        self.assertEqual(texts.pick(RU_ONLY, 'de'), 'рус', 'банк без английского не роняет выбор')

    def test_assertion_prose_falls_back_through_the_same_chain(self):
        kernel = self.make_tools_kernel()
        with as_module('tester'):
            kernel.rules.kernel_register_assertion_atomic(
                'probe.lang', lambda argument: True, (), True, 'тест',
                prose={'ru': lambda params: 'рус', 'en': lambda params: 'eng'})
        assertion = next(a for a in kernel.rules.kernel_get_assertions_atomic() if a.name == 'probe.lang')
        self.assertEqual(assertion.prose({}, 'ru'), 'рус')
        self.assertEqual(assertion.prose({}, 'de'), language.pick_text({'ru': 'рус', 'en': 'eng'}, 'de'))
        self.assertEqual(assertion.prose({}, None), 'eng')


class SharedGatesTest(ToolsContractCase):
    def test_identifier_gate_is_shared(self):
        self.assertEqual(names.check_identifier('Abc_1', ValueError, 'имя'), 'abc_1')
        for bad in ('1abc', 'a-b', 'й', '', 'a b'):
            with self.assertRaises(ValueError):
                names.check_identifier(bad, ValueError, 'имя')
        self.assertIs(tools_gates.check_name.__globals__['check_identifier'], names.check_identifier)
        self.assertIs(rules_gates.check_name.__globals__['check_identifier'], names.check_identifier)
        # Специфика поверх общего: префикс `kernel_` у тулов; сегменты и позитивная форма у утверждений.
        self.assertEqual(tools_gates.check_name('My_Tool'), 'my_tool')
        with self.assertRaises(ToolRegistrationError):
            tools_gates.check_name('kernel_x')
        with self.assertRaises(ToolRegistrationError):
            tools_gates.check_name('1x')
        self.assertEqual(rules_gates.check_name('Str.Is_Empty'), 'str.is_empty')
        for bad in ('single', 'str.1x', 'str.not_empty', 'str.a-b'):
            with self.assertRaises(AssertionRegistrationError):
                rules_gates.check_name(bad)

    def test_language_bank_gate_is_shared(self):
        self.assertIs(tools_gates.check_description.__globals__['check_language_bank'], language.check_language_bank)
        self.assertIs(rules_gates.check_prose.__globals__['check_language_bank'], language.check_language_bank)
        with self.assertRaises(ValueError):
            language.check_language_bank('x', {'ru': 'a'}, ValueError, 'описание', lambda value: isinstance(value, str))
        with self.assertRaises(ValueError):
            language.check_language_bank('x', {'ru': 'a', 'en': 1}, ValueError, 'описание',
                                         lambda value: isinstance(value, str))
        language.check_language_bank('x', BANK, ValueError, 'описание', lambda value: isinstance(value, str))
        with self.assertRaises(ToolRegistrationError):
            tools_gates.check_description('t', {'ru': 'a'})
        with self.assertRaises(AssertionRegistrationError):
            rules_gates.check_prose('a.b', {'ru': lambda p: 'a'}, language.REQUIRED_LANGUAGES)
        with self.assertRaises(AssertionRegistrationError):
            rules_gates.check_prose('a.b', {'ru': lambda p: 'a', 'en': 'text'}, language.REQUIRED_LANGUAGES)
