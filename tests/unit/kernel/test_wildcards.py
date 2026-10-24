# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сопоставитель шаблонов `*`/`?` — один на ядро: `kernel/lib/wildcards.py` (ревизия 1.1–1.10, этап 8, F-04/F-22;
арх 044 §7а: без регулярных выражений). Таблица — объединение прежних unit-тестов `wildcard_match` утверждений и
проверок либы; утверждение `str.matches_wildcard` зовёт либу."""

from kernel.lib import wildcards
from kernel.rules.builtin import str_
from tests._support import world
from tests.base import FmaosTestCase

#: (текст, шаблон, регистр важен, ожидание)
TABLE = (
    ('report-2026.txt', 'report-*.t?t', True, True),
    ('report.txt', 'rep?rt*x', True, False),
    ('', '*', True, True),
    ('', '', True, True),
    ('', '?', True, False),
    ('a', '', True, False),
    ('A.TXT', '*.txt', False, True),
    ('A.TXT', '*.txt', True, False),
    ('Ёжик', 'ёж*', False, True),
    ('abc', 'a*c', True, True),
    ('abc', '*b*', True, True),
    ('abc', 'a?c', True, True),
    ('abc', 'a??c', True, False),
    ('sys.time.now', 'sys.time.*', True, True),
    ('sys.timer', 'sys.time.*', True, False),
    ('a*b', 'a*b', True, True),
    ('a*b', 'a\\*b', True, True),              # экранированная звёздочка — буквальная
    ('a\\xb', 'a\\\\?b', True, True),           # экранированная косая — буквальная косая
)


class WildcardsTest(FmaosTestCase):
    def test_table(self):
        for text, pattern, case_sensitive, expected in TABLE:
            with self.subTest(text=text, pattern=pattern, case_sensitive=case_sensitive):
                self.assertIs(wildcards.matches(pattern, text, case_sensitive=case_sensitive), expected)

    def test_backslash_escapes_the_next_character(self):
        self.assertTrue(wildcards.matches('a\\*b', 'a*b'))
        self.assertFalse(wildcards.matches('a\\*b', 'axxb'))
        self.assertTrue(wildcards.matches('a\\', 'a\\'))                    # висячая косая — литерал
        self.assertTrue(wildcards.matches('a\\\\b', 'a\\b'))

    def test_default_is_case_sensitive_as_before(self):
        self.assertTrue(wildcards.matches('a*', 'abc'))
        self.assertFalse(wildcards.matches('a*', 'ABC'))

    def test_no_exponential_backtracking(self):
        started = world.perf_counter()
        self.assertFalse(wildcards.matches('*a*a*a*a*a*a*a*a*b', 'a' * 20_000))
        self.assertLess(world.perf_counter() - started, 5.0)

    def test_assertion_module_has_no_matcher_of_its_own(self):
        self.assertFalse(hasattr(str_, 'wildcard_match'))
        self.assertFalse(hasattr(str_, '_wildcard_tokens'))

    def test_matches_any_and_check_patterns_unchanged(self):
        self.assertTrue(wildcards.matches_any(('x.*', 'sys.*'), 'sys.pid'))
        self.assertEqual(wildcards.check_patterns(['a', 'b*']), ('a', 'b*'))
        with self.assertRaises(ValueError):
            wildcards.check_patterns([''])

    def test_classes_only_with_the_flag(self):
        """Классы `[...]` (решение владельца 23.10, арх 040 §6.3): без флага `[` — буквальный, как раньше."""
        self.assertFalse(wildcards.matches('[ab]c', 'ac'))
        self.assertTrue(wildcards.matches('[ab]c', '[ab]c'))
        table = (('[ab]c', 'ac', True), ('[ab]c', 'cc', False), ('[!ab]c', 'cc', True), ('[^ab]c', 'ac', False),
                 ('[a-z]1', 'q1', True), ('[a-z]1', 'Q1', False), ('[]a]x', ']x', True), ('[!]]x', ']x', False),
                 ('[a-]x', '-x', True), ('[-a]x', '-x', True), ('[abc', '[abc', True), ('[\\]]x', ']x', True),
                 ('*.[ch]', 'main.c', True), ('*.[ch]', 'main.py', False), ('*[0-9]', 'v7', True))
        for pattern, text, expected in table:
            with self.subTest(pattern=pattern, text=text):
                self.assertIs(wildcards.matches(pattern, text, classes=True), expected)
        self.assertTrue(wildcards.matches('[A-Z].TXT', 'b.txt', case_sensitive=False, classes=True))

    def test_no_exponential_backtracking_with_classes(self):
        started = world.perf_counter()
        self.assertFalse(wildcards.matches('*[a]*[a]*[a]*[a]*[a]*[a]*b', 'a' * 20_000, classes=True))
        self.assertLess(world.perf_counter() - started, 5.0)
