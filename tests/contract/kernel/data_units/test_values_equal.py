# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Одно сравнение значений на ядро — `kernel/lib/values.py::values_equal` (ревизия 1.1–1.10, этап 5, F-03 следствие):
предикаты поиска и утверждение `same` зовут его; семантика — объединение прежних."""
import decimal
import fractions

from kernel.entities import predicates
from kernel.lib.values import values_equal
from kernel.rules.builtin import _base
from tests.base import FmaosTestCase

TABLE = (
    # (left, right, case_sensitive, ожидание)
    (True, 1, False, False),
    (1, True, False, False),
    (True, True, False, True),
    (1, 1.0, False, True),
    (decimal.Decimal('1'), 1, False, True),
    (fractions.Fraction(1, 2), 0.5, False, True),
    ('A', 'a', False, True),
    ('A', 'a', True, False),
    ('Ёж', 'ёж', False, True),
    ((1,), [1], False, False),             # контейнеры — через `==`: кортеж и список не равны
    ([1, 'a'], [1, 'a'], False, True),
    ((1, 'a'), (1, 'A'), False, False),     # внутри контейнеров регистр не складывается
    ({'k': 1}, {'k': 1}, False, True),
    ('1', 1, False, False),
    (None, None, False, True),
    (None, 0, False, False),
)


class ValuesEqualTest(FmaosTestCase):
    def test_table(self):
        for left, right, case_sensitive, expected in TABLE:
            with self.subTest(left=left, right=right, case_sensitive=case_sensitive):
                self.assertIs(values_equal(left, right, case_sensitive=case_sensitive), expected)
                self.assertIs(values_equal(right, left, case_sensitive=case_sensitive), expected)

    def test_consumers_are_the_same_function(self):
        self.assertIs(_base.same.__globals__['values_equal'], values_equal)
        self.assertIs(predicates.__dict__['values_equal'], values_equal)
        self.assertFalse(hasattr(predicates, '_values_equal'))
        for left, right, case_sensitive, expected in TABLE:
            self.assertIs(_base.same(left, right, case_sensitive), expected)
        self.assertTrue(predicates.MessagePredicate(meta_key='k', meta_condition=predicates.COND_EQUALS,
                                                    meta_value='A') is not None)
