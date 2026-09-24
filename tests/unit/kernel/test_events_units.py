# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Unit-тесты захода 1.4: детектор повторений, скоуп по имени, `HandlerResult`, настройки, реестр объявленных операций."""
from kernel.events import (EMPTY_RESULT, SCOPE_OUTSIDE_LOCK, SCOPE_UNDER_LOCK, EventVetoedError, HandlerResult,
                           declare_operation_events, declared_operation_events, find_cascade_ring, scope_of_name)
from kernel.lib.repetition import Repetition, find_repetition
from kernel.events.model import EmitResult, EventPayload
from kernel.settings import KernelSettings
from tests.base import FmaosTestCase
from tests.contract.kernel.kernel_lock_and_context._support import KernelContractCase


class KernelRepetitionDoorTest(KernelContractCase):
    def test_kernel_find_repetition_atomic(self):
        kernel = self.make_kernel()
        found = kernel.kernel_find_repetition_atomic(('a', 'b', 'a', 'b', 'a', 'b'))
        self.assertEqual((found.pattern, found.repeats), (('a', 'b'), 3))
        self.assertIsNone(kernel.kernel_find_repetition_atomic('abc'))
        self.assertIsNone(kernel.kernel_find_repetition_atomic('aaaa', min_period=2))


class RepetitionTest(FmaosTestCase):
    def test_kernel_utility_reports_pattern_and_repeats(self):
        self.assertIsNone(find_repetition(()))
        self.assertIsNone(find_repetition(('a',)))
        self.assertIsNone(find_repetition(('a', 'b', 'a')))                        # полтора периода — не повтор
        self.assertIsNone(find_repetition(('a', 'b', 'c', 'a', 'b')))
        self.assertEqual(find_repetition(('a', 'a', 'a', 'a')), Repetition(('a',), 1, 4))
        self.assertEqual(find_repetition(('a', 'b', 'a', 'b')), Repetition(('a', 'b'), 2, 2))
        self.assertEqual(find_repetition(('x', 'a', 'b', 'a', 'b')), Repetition(('a', 'b'), 2, 2))
        self.assertEqual(find_repetition(('a', 'b', 'c', 'a', 'b', 'c')), Repetition(('a', 'b', 'c'), 3, 2))
        self.assertEqual(find_repetition(('a', 'b', 'b', 'a', 'b', 'b')), Repetition(('a', 'b', 'b'), 3, 2))
        long = ('A',) + ('B', 'C', 'D', 'E', 'F') * 5
        self.assertEqual(find_repetition(long), Repetition(('B', 'C', 'D', 'E', 'F'), 5, 5))
        self.assertEqual(find_repetition(long).length, 25)
        self.assertEqual(find_repetition('abcabcabc'), Repetition(('a', 'b', 'c'), 3, 3))
        self.assertEqual(find_repetition([1, 2, 1, 2, 1, 2], min_repeats=3), Repetition((1, 2), 2, 3))
        self.assertIsNone(find_repetition([1, 2, 1, 2], min_repeats=3))
        # Самый длинный периодический суффикс, не самый короткий: (x a a) × 2, а не (a) × 2.
        self.assertEqual(find_repetition(('x', 'a', 'a', 'x', 'a', 'a')), Repetition(('x', 'a', 'a'), 3, 2))
        from kernel.lib.repetition import MAX_ELEMENTS
        self.assertEqual(find_repetition('ab' * (MAX_ELEMENTS // 2)).repeats, MAX_ELEMENTS // 2)   # потолок включительно
        with self.assertRaises(ValueError):
            find_repetition('a' * (MAX_ELEMENTS + 1))
        with self.assertRaises(ValueError):
            find_repetition(('a',), min_period=0)
        with self.assertRaises(ValueError):
            find_repetition(('a',), min_repeats=1)

    def test_cascade_rule_ignores_period_one(self):
        self.assertIsNone(find_cascade_ring(('a', 'a', 'a', 'a')))
        self.assertIsNone(find_cascade_ring(('a', 'b', 'a')))
        self.assertEqual(find_cascade_ring(('a', 'b', 'a', 'b')).pattern, ('a', 'b'))
        self.assertEqual(find_cascade_ring(('a', 'b', 'c', 'a', 'b', 'c')).repeats, 2)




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


class KernelTasksTest(KernelContractCase):
    def test_task_frame_is_pushed_inside_kernel_task(self):
        import asyncio
        from kernel.action_context import action_context_snapshot
        from kernel.tasks import spawn_kernel_task
        from tests.contract.sync._support import QUANTUM, deadline_sanity
        seen = {}

        async def body(x):
            seen['frames'] = tuple((f.kind, f.entity) for f in action_context_snapshot())
            return x * 2

        async def main():
            handle = spawn_kernel_task(body, 21, name='unit-task', loop=asyncio.get_running_loop())
            return await handle.result_async(deadline_sanity(), QUANTUM)

        self.assertEqual(asyncio.run(main()), 42)
        self.assertEqual(seen['frames'], (('task', 'unit-task'),))
        with self.assertRaises(TypeError):
            from kernel.tasks import schedule_kernel_task
            schedule_kernel_task('nope', body, (), None, None)
