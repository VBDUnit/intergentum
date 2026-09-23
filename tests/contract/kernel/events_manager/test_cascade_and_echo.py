# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Каскад, детектор повторений, анти-эхо (концепт 050 «Дисциплина»; арх 050 §3.1, §5; ТЗ §3 п.9–10)."""
from kernel.action_context import action_context_snapshot
from kernel.events import EventCascadeError, FORM_SYNC, cascade_depth
from tests.contract.kernel.events_manager._support import UNDER, UNDER_2, EventsContractCase, Note, as_module
from tests.contract.kernel.kernel_lock_and_context._support import settings

#: Порог каскада в тестах — канонический дефолт (концепт 050: 16).
LIMIT = 16


def _emitting(kernel, name, tag):
    def handler(payload):
        kernel.subsystem('emitter').emit_atomic(name, Note(text=tag))
    handler.__name__ = f'on_{tag}'
    return handler


class CascadeDepthTest(EventsContractCase):
    def test_depth_limit_error_names_tail_and_depth_restored(self):
        """Каждый из 20 модулей на событии A снова эмитит A: глубина 16 проходит, 17 → ошибка каскада с хвостом."""
        kernel = self.make_events_kernel()
        for i in range(LIMIT + 4):
            with as_module(f'm{i:02d}'):
                kernel.events.kernel_subscribe_atomic(UNDER, _emitting(kernel, UNDER, f'm{i:02d}'), FORM_SYNC)
        self.assertEqual(cascade_depth(), 0)
        with self.assertRaises(EventCascadeError) as caught:
            kernel.subsystem('emitter').emit_atomic(UNDER, Note(text='root'))
        text = str(caught.exception)
        self.assertIn(str(LIMIT), text)
        self.assertIn(UNDER, text)
        self.assertEqual(caught.exception.depth, LIMIT + 1)
        self.assertEqual(len(caught.exception.tail), LIMIT + 1)
        self.assertEqual(cascade_depth(), 0)                        # `finally` вернул глубину
        self.assertEqual(action_context_snapshot(), ())
        self.assertFalse(kernel.lock.is_held_by_current_context())
        errors = self.notifications(kernel, code='events.cascade_exceeded', severity='ERROR')
        self.assertEqual(len(errors), 1)
        self.assert_no_warnings(kernel, allowed=('events.cascade_exceeded',))

    def test_depth_below_limit_is_legal(self):
        kernel = self.make_events_kernel()
        for i in range(LIMIT - 1):
            with as_module(f'm{i:02d}'):
                kernel.events.kernel_subscribe_atomic(UNDER, _emitting(kernel, UNDER, f'm{i:02d}'), FORM_SYNC)
        kernel.subsystem('emitter').emit_atomic(UNDER, Note(text='root'))   # глубина ровно 16 — предел включительно
        self.assertEqual(cascade_depth(), 0)
        self.assert_no_warnings(kernel)

    def test_limit_from_settings(self):
        kernel = self.make_events_kernel(settings=settings(event_cascade_limit=3))
        for i in range(5):
            with as_module(f'm{i}'):
                kernel.events.kernel_subscribe_atomic(UNDER, _emitting(kernel, UNDER, f'm{i}'), FORM_SYNC)
        with self.assertRaises(EventCascadeError) as caught:
            kernel.subsystem('emitter').emit_atomic(UNDER, Note())
        self.assertEqual(caught.exception.depth, 4)


class RepetitionDetectorTest(EventsContractCase):
    def test_a_b_a_b_cut_before_limit(self):
        """Кольцо A→B→A→B через разные модули рвётся детектором повторений раньше порога глубины."""
        kernel = self.make_events_kernel()
        for i in range(LIMIT):
            with as_module(f'xa{i:02d}'):
                kernel.events.kernel_subscribe_atomic(UNDER, _emitting(kernel, UNDER_2, f'xa{i:02d}'), FORM_SYNC)
            with as_module(f'xb{i:02d}'):
                kernel.events.kernel_subscribe_atomic(UNDER_2, _emitting(kernel, UNDER, f'xb{i:02d}'), FORM_SYNC)
        with self.assertRaises(EventCascadeError) as caught:
            kernel.subsystem('emitter').emit_atomic(UNDER, Note())
        self.assertLess(caught.exception.depth, LIMIT)
        self.assertEqual(caught.exception.tail, (UNDER, UNDER_2, UNDER, UNDER_2))
        self.assertIn('повтор', str(caught.exception))
        self.assertEqual(cascade_depth(), 0)
        self.assert_no_warnings(kernel, allowed=('events.cascade_exceeded',))

    def test_depth_restored_after_handler_exception(self):
        kernel = self.make_events_kernel()

        def boom(payload):
            raise RuntimeError('упал внутри каскада')

        with as_module('a'):
            kernel.events.kernel_subscribe_atomic(UNDER, _emitting(kernel, UNDER_2, 'a'), FORM_SYNC)
        with as_module('b'):
            kernel.events.kernel_subscribe_atomic(UNDER_2, boom, FORM_SYNC)
        with self.assertRaises(RuntimeError):
            kernel.subsystem('emitter').emit_atomic(UNDER, Note())
        self.assertEqual(cascade_depth(), 0)
        with as_module('b'):
            kernel.events.kernel_unsubscribe_all_of_atomic('b')
        kernel.subsystem('emitter').emit_atomic(UNDER, Note())          # следующий эмит работает с нуля
        self.assertEqual(cascade_depth(), 0)
        self.assert_no_warnings(kernel, allowed=('events.subscription_auto_removed',))


class AntiEchoTest(EventsContractCase):
    def test_handler_does_not_receive_its_own_offspring_other_module_does(self):
        kernel = self.make_events_kernel()
        seen = []

        def echoing(payload):
            seen.append(('echoing', payload.text))
            if payload.text == 'root':
                kernel.subsystem('emitter').emit_atomic(UNDER, Note(text='offspring'))

        def other(payload):
            seen.append(('other', payload.text))

        with as_module('echo'):
            kernel.events.kernel_subscribe_atomic(UNDER, echoing, FORM_SYNC, priority=10)
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(UNDER, other, FORM_SYNC)
        result = kernel.subsystem('emitter').emit_atomic(UNDER, Note(text='root'))
        self.assertEqual(seen, [('echoing', 'root'), ('other', 'offspring'), ('other', 'root')])
        self.assertEqual(result.delivered, ('echo', 'watcher'))
        self.assertEqual(result.echoes, ())
        self.assertEqual(cascade_depth(), 0)
        self.assert_no_warnings(kernel)

    def test_echo_is_per_event_not_per_module(self):
        """Тот же модуль на ДРУГОМ событии внутри своего обработчика — получает: эхо считается по паре (модуль, событие)."""
        kernel = self.make_events_kernel()
        seen = []

        def on_under(payload):
            seen.append(UNDER)
            kernel.subsystem('emitter').emit_atomic(UNDER_2, Note())

        def on_under_2(payload):
            seen.append(UNDER_2)

        with as_module('same'):
            kernel.events.kernel_subscribe_atomic(UNDER, on_under, FORM_SYNC)
            kernel.events.kernel_subscribe_atomic(UNDER_2, on_under_2, FORM_SYNC)
        kernel.subsystem('emitter').emit_atomic(UNDER, Note())
        self.assertEqual(seen, [UNDER, UNDER_2])
        self.assert_no_warnings(kernel)
