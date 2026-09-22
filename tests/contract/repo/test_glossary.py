# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейт реестра имён: глоссарий собирается и классифицирует короткие имена ядра по правилам вердикта.

Источник: плашка дисциплины п.11 («имена — по файлам, не по памяти»); `000` («функций ядра без
классового постфикса не существует»); вердикты ревизии захода 03 — короткое имя ядра без постфикса
может быть переменной ядерного сегмента (`040` §5.1), упоминанием снесённого, меткой архитектора или
семейным упоминанием при существующей полной форме, и ни одно из этого не является нарушением канона.

Тест держит именно классификацию, а не числа: счёт имён меняется с каждым новым арх-доком, и тест на
«тулов ровно 222» был бы ложным стражем — он краснел бы от нормальной работы над документацией.
"""
import os
import tomllib
import unittest

from tests.base import ROOT, FmaosTestCase

GLOSSARY_TOML = os.path.join(ROOT, 'docs_ru', 'dev', 'registries', 'glossary.toml')
GLOSSARY_MD = os.path.join(ROOT, 'docs_ru', 'dev', 'registries', 'GLOSSARY.md')

#: Виды, пустота которых означала бы сломанное извлечение, а не бедный канон.
REQUIRED_KINDS = ('kernel_function', 'act', 'assertion', 'tool', 'module', 'event_derived', 'event_semantic')
#: Имена, помеченные в каноне как снесённые: в реестре их быть не должно.
REMOVED = ('kernel_get_feed_generation', 'kernel_substitute_global_variables', 'kernel_take_snapshot')
#: Короткие формы при существующих полных: семейные упоминания, а не отдельные функции.
FAMILY_MENTIONS = (('kernel_notify', 'kernel_notify_atomic'),
                   ('kernel_render_text', 'kernel_render_text_non_atomic'),
                   ('kernel_find_acts', 'kernel_find_acts_atomic'))


def _registry():
    with open(GLOSSARY_TOML, 'rb') as f:
        return tomllib.load(f)


class GlossaryTest(FmaosTestCase):
    """Реестр имён собран и разложен по видам."""

    def test_both_outputs_exist(self):
        """Оба выхода на месте: `.md` людям, `.toml` инструментам — их пишет один генератор."""
        self.assertTrue(os.path.exists(GLOSSARY_MD))
        self.assertTrue(os.path.exists(GLOSSARY_TOML))

    def test_required_kinds_are_not_empty(self):
        """Ни один несущий вид не пуст: пустота здесь — сломанное извлечение, а не отсутствие имён."""
        data = _registry()
        empty = [kind for kind in REQUIRED_KINDS if not data.get(kind)]
        self.assertEqual(empty, [])

    def test_no_kernel_function_without_postfix(self):
        """В реестре нет ни одной функции ядра без классового постфикса (`000`: таких не существует)."""
        postfixes = ('_atomic', '_long_atomic', '_non_atomic', '_async')
        bad = [name for name in _registry()['kernel_function'] if not name.endswith(postfixes)]
        self.assertEqual(bad, [])

    def test_kernel_pause_is_a_variable(self):
        """`kernel_pause` — переменная ядерного сегмента, а не функция: у переменных постфиксов нет."""
        data = _registry()
        self.assertIn('kernel_pause', data['global_variable'])
        self.assertNotIn('kernel_pause', data['kernel_function'])

    def test_removed_names_are_not_in_the_registry(self):
        """Имена, помеченные в каноне как снесённые, в реестр не попадают."""
        functions = _registry()['kernel_function']
        for name in REMOVED:
            self.assertNotIn(name, functions)

    def test_family_mention_yields_to_the_full_form(self):
        """Короткая форма при существующей полной — ссылка на семейство: в реестре живёт полная."""
        functions = _registry()['kernel_function']
        for short, full in FAMILY_MENTIONS:
            self.assertIn(full, functions)
            self.assertNotIn(short, functions)

    def test_architect_label_is_not_a_name(self):
        """Метка архитектора (`kernel_review`) именем не считается ни в одном виде."""
        data = _registry()
        for kind, names in data.items():
            if isinstance(names, list):
                self.assertNotIn('kernel_review', names, f'метка попала в вид {kind}')

    def test_setting_families_are_kept(self):
        """Секции-семейства настроек остаются в реестре: секция существует, и это надо видеть."""
        families = [name for name in _registry()['setting'] if '*' in name or '<' in name]
        self.assertTrue(families, 'семейства настроек отброшены — а вердикт велит их показывать')

    def test_counts_match_the_lists(self):
        """Счётчики не расходятся со списками: иначе сводка врёт, а по ней читают реестр."""
        data = _registry()
        for kind, count in data['counts'].items():
            if kind == 'conflicts':
                continue
            self.assertEqual(len(data[kind]), count, f'вид {kind}')


if __name__ == '__main__':
    unittest.main()
