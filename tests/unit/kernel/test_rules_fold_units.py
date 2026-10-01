# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения: приведение строки к виду сравнения стоит на либе нормализации текста, фабрика проз одна
(ревизия 1.1–1.10, этап 9, F-12; концепт 040 §6)."""
from kernel.lib import text_normalize as tn
from kernel.rules import engine
from kernel.rules.builtin import _base
from tests.base import FmaosTestCase


class FoldTest(FmaosTestCase):
    def test_fold_equals_normalize_with_lower_and_yo_pairs(self):
        expected = tn.normalize('Ёж', (('cased', {'mode': 'lower'}), ('replaced_in_order', {'pairs': tn.DEFAULT_YO_PAIRS})))
        self.assertEqual(_base.fold('Ёж', case_sensitive=False, yo_equals_ye=True), expected)
        self.assertEqual(expected, 'еж')

    def test_fold_keeps_casefold_semantics_and_yo_replacement_in_both_cases(self):
        self.assertEqual(_base.fold('Straße', False), 'strasse')          # casefold, не lower
        self.assertEqual(_base.fold('Ёж', True, yo_equals_ye=True), 'Еж')  # регистр важен: ё→е и Ё→Е
        self.assertEqual(_base.fold('Ёж', True), 'Ёж')

    def test_fold_is_a_composition_of_the_library(self):
        """Вердикт архитектора (ревизия 1.1–1.10, вопрос 10): у `cased` есть режим `casefold`; `fold` — чистая композиция."""
        self.assertEqual(tn.cased('Straße', 'casefold'), 'strasse')
        self.assertEqual(tn.cased('Straße', 'lower'), 'straße')
        for text in ('Ёж', 'ЁЖИК-ёжик', 'Straße', 'MIXED ёЁ'):
            for case_sensitive in (False, True):
                steps = (() if case_sensitive else (('cased', {'mode': 'casefold'}),)) + \
                        (('replaced_in_order', {'pairs': tn.DEFAULT_YO_PAIRS}),)
                self.assertEqual(_base.fold(text, case_sensitive, yo_equals_ye=True), tn.normalize(text, steps), text)


class ProsesTest(FmaosTestCase):
    def test_engine_has_no_prose_factory_of_its_own(self):
        self.assertFalse(hasattr(engine, '_prose'))
        self.assertIs(engine.proses, _base.proses)

    def test_proses_render_both_languages(self):
        prose = _base.proses('не {x}', 'not {x}')
        self.assertEqual(prose['ru']({'x': 'a'}), 'не a')
        self.assertEqual(prose['en']({'x': 'a'}), 'not a')
