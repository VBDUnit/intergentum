# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стресс менеджера событий (ТЗ 1.4 §1 «гейт»; навык `events-manager` §9) — только под `--slow`.

Стадо потоков подписывается и отписывается, пока другое стадо эмитит: снимок подписчиков цел — ни одного
порванного перебора, ни одного исключения, счётчик доставок равен сумме по обработчикам.
"""
from kernel.events import FORM_SYNC
from sync.atomic import Atomic
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.kernel.events_manager._support import FREE, EventsContractCase, Note, as_module
from tests.contract.kernel.kernel_lock_and_context._support import settings
from tests.contract.sync._support import QUANTUM, deadline_sanity

SUBSCRIBERS, EMITTERS, ROUNDS, EMITS = 64, 64, 200, 500
GATE_QUANTUM = 0.1
STRESS_DEADLINE = 180.0
#: Порог сторожа долгого удержания в стрессе: 128 готовых потоков на GIL-сборке — держатель замка вытесняется
#: на десятки мс не из-за длины операции, а из-за очереди к интерпретатору (5 мс × число потоков); сторож
#: меряет операцию, а не планировщик, и в стрессе его порог поднят до секунды, чтобы он ловил только зависание.
STRESS_HOLD_THRESHOLD = 1.0


class EventsStressTest(EventsContractCase):
    def test_subscriptions_churn_under_emits(self):
        self._configure_mass()
        kernel = self.make_events_kernel(settings=settings(long_hold_threshold=STRESS_HOLD_THRESHOLD))
        gate = ManualResetEvent(name='gate')
        delivered = Atomic(0)

        def make(owner):
            def handler(payload):
                delivered.increment()
            handler.__name__ = f'on_{owner}'
            return handler

        def churn(i):
            owner = f'm{i:03d}'
            handler = make(owner)
            gate.wait(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
            with as_module(owner):
                for _ in range(ROUNDS):
                    sub_id = kernel.events.kernel_subscribe_atomic(FREE, handler, FORM_SYNC)
                    if not kernel.events.kernel_unsubscribe_atomic(sub_id):
                        raise AssertionError('своя подписка не нашлась')
            return ROUNDS

        def emit():
            gate.wait(deadline_sanity(STRESS_DEADLINE), GATE_QUANTUM)
            total = 0
            for _ in range(EMITS):
                total += len(kernel.events.kernel_emit_non_atomic(FREE, Note(text='x')).delivered)
            return total

        handles = [spawn_thread(churn, sanity=deadline_sanity(STRESS_DEADLINE), name=f'churn-{i}', args=(i,))
                   for i in range(SUBSCRIBERS)]
        handles += [spawn_thread(emit, sanity=deadline_sanity(STRESS_DEADLINE), name=f'emit-{i}') for i in range(EMITTERS)]
        gate.set()
        results = [h.result(deadline_sanity(STRESS_DEADLINE), QUANTUM) for h in handles]
        self.assertEqual(sum(results[:SUBSCRIBERS]), SUBSCRIBERS * ROUNDS)
        self.assertEqual(sum(results[SUBSCRIBERS:]), delivered.get())
        self.assertEqual(kernel.events.kernel_get_subscriptions_atomic(FREE), ())
        self.assert_no_warnings(kernel)
