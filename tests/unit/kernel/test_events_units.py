# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Unit-тесты захода 1.4: детектор повторений, скоуп по имени, `HandlerResult`, настройки, реестр объявленных операций."""
from kernel.events import (EMPTY_RESULT, SCOPE_OUTSIDE_LOCK, SCOPE_UNDER_LOCK, EventVetoedError, HandlerResult,
                           declare_operation_events, declared_operation_events, find_repetition, scope_of_name)
from kernel.events.model import EmitResult, EventPayload
from kernel.settings import KernelSettings
from tests.base import FmaosTestCase


class RepetitionTest(FmaosTestCase):
    def test_periods(self):
        self.assertEqual(find_repetition(()), 0)
        self.assertEqual(find_repetition(('a',)), 0)
        self.assertEqual(find_repetition(('a', 'a', 'a', 'a')), 0)             # период 1 — не кольцо, его меряет порог
        self.assertEqual(find_repetition(('a', 'b', 'a')), 0)                  # полтора периода — ещё нет
        self.assertEqual(find_repetition(('a', 'b', 'a', 'b')), 2)
        self.assertEqual(find_repetition(('x', 'a', 'b', 'a', 'b')), 2)
        self.assertEqual(find_repetition(('a', 'b', 'c', 'a', 'b', 'c')), 3)
        self.assertEqual(find_repetition(('a', 'b', 'b', 'a', 'b', 'b')), 3)
        self.assertEqual(find_repetition(('a', 'b', 'c', 'a', 'b')), 0)


class ScopeAndResultTest(FmaosTestCase):
    def test_scope_of_name_prefers_longer_postfix(self):
        self.assertEqual(scope_of_name('x_non_atomic'), SCOPE_OUTSIDE_LOCK)
        self.assertEqual(scope_of_name('x_long_atomic'), SCOPE_UNDER_LOCK)
        self.assertEqual(scope_of_name('x_atomic'), SCOPE_UNDER_LOCK)
        self.assertEqual(scope_of_name('x_async'), SCOPE_OUTSIDE_LOCK)
        self.assertIsNone(scope_of_name('x'))

    def test_handler_result_forms(self):
        self.assertEqual((HandlerResult.stop().stopped, HandlerResult.stop().veto_reason), (True, None))
        veto = HandlerResult.veto('нет')
        self.assertEqual((veto.stopped, veto.veto_reason, veto.substitutions), (False, 'нет', None))
        sub = HandlerResult.substitute(a=1).with_substitution(b=2)
        self.assertEqual(sub.substitutions, {'a': 1, 'b': 2})
        self.assertIn('HandlerResult', repr(sub))
        with self.assertRaises(ValueError):
            HandlerResult(substitutions={})

    def test_empty_result_and_veto_error(self):
        self.assertIs(EMPTY_RESULT.payload, None)
        self.assertFalse(EMPTY_RESULT.vetoed)
        EMPTY_RESULT.raise_if_vetoed()
        result = EmitResult(payload=EventPayload(event='e_atomic'), vetoes=(('m', 'причина'),))
        with self.assertRaises(EventVetoedError) as caught:
            result.raise_if_vetoed()
        self.assertEqual(caught.exception.event, 'e_atomic')

    def test_settings_cascade_limit(self):
        self.assertEqual(KernelSettings().event_cascade_limit, 16)
        for bad in (0, -1, True, 2.5):
            with self.assertRaises(ValueError):
                KernelSettings(event_cascade_limit=bad)
        self.assertIn('event_cascade_limit', repr(KernelSettings()))

    def test_declared_registry(self):
        pair = declare_operation_events('kernel_set_unit_thing_non_atomic')
        self.assertEqual(pair, ('before_kernel_set_unit_thing_non_atomic', 'after_kernel_set_unit_thing_non_atomic'))
        self.assertEqual(declare_operation_events('kernel_set_unit_thing_non_atomic'), pair)   # идемпотентно
        names = {name: scope for name, scope, _ in declared_operation_events()}
        self.assertEqual(names['after_kernel_set_unit_thing_non_atomic'], SCOPE_OUTSIDE_LOCK)
        with self.assertRaises(ValueError):
            declare_operation_events('not_kernel_thing_atomic')
