# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утилитарные функции ядра о функциях (`kernel/lib/callables.py`; вердикт архитектора при сдаче 1.11в): чистые
проверки «захватывает ли функция переменные» и «вложенная ли она» — одна правда для гейтов актов, тулов и задачи
воркера. Чистые функции без побочных эффектов — без постфикса класса, как остальные либы ядра."""
from kernel.lib.callables import free_variables, is_lambda, is_nested
from tests.base import FmaosTestCase


def module_level():
    return 1


def make_closure():
    captured = 5

    def inner():
        return captured
    return inner


def make_nested_without_closure():
    def inner():
        return 1
    return inner


class CallablesTest(FmaosTestCase):
    def test_module_level_function_is_clean(self):
        self.assertEqual(free_variables(module_level), ())
        self.assertFalse(is_nested(module_level))
        self.assertFalse(is_lambda(module_level))

    def test_closure_reports_captured_names(self):
        inner = make_closure()
        self.assertEqual(free_variables(inner), ('captured',))
        self.assertTrue(is_nested(inner))

    def test_nested_without_closure_is_nested_but_captures_nothing(self):
        inner = make_nested_without_closure()
        self.assertEqual(free_variables(inner), ())
        self.assertTrue(is_nested(inner))

    def test_lambda(self):
        anonymous = lambda: 1                     # noqa: E731 — проверяем именно лямбду
        self.assertTrue(is_lambda(anonymous))
        self.assertEqual(free_variables(anonymous), ())

    def test_results_are_pure(self):
        inner = make_closure()
        self.assertEqual(free_variables(inner), free_variables(inner))
        self.assertIsInstance(free_variables(inner), tuple)
