# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Гейты канона `KernelLock` и декораторов (арх 040 §2; навык `kernel-lock` §2–§3, §6; ТЗ §3 п.3–5, п.9)."""

from kernel.lock import (AtomicPostfixError, OperationDeadlineError, atomic_operation, check_deadline,
                         in_atomic_operation, long_atomic_operation)
from kernel.subsystem import KernelSubsystem
from sync.errors import WaitExhaustedError
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests._support import world
from tests.contract.kernel.kernel_lock_and_context._support import KernelContractCase, settings
from tests.contract.sync._support import QUANTUM, deadline_sanity


class Ops(KernelSubsystem):
    """Подсистема с атомарными операциями для тестов."""

    def __init__(self, kernel):
        super().__init__(kernel, 'ops')
        self.seen = []

    @atomic_operation('ops.outer')
    def outer_atomic(self):
        self.seen.append(('outer-before', self._kernel.lock.current_operation()[0], in_atomic_operation()))
        self.inner_atomic()
        self.seen.append(('outer-after', self._kernel.lock.current_operation()[0], in_atomic_operation()))
        return 'outer'

    @atomic_operation('ops.inner')
    def inner_atomic(self):
        self.seen.append(('inner', self._kernel.lock.current_operation()[0], in_atomic_operation()))
        return 'inner'

    @atomic_operation('ops.observe')
    def observe_atomic(self):
        return self._kernel.lock.current_operation()

    @atomic_operation('ops.failing')
    def failing_atomic(self):
        raise KeyError('boom')

    @atomic_operation('ops.holding')
    def holding_atomic(self, started, release):
        started.set()
        release.wait(deadline_sanity(), QUANTUM)
        return 'held'

    @long_atomic_operation('ops.slow', deadline=0.001)
    def slow_long_atomic(self):
        stop_at = world.monotonic() + 0.01
        while world.monotonic() < stop_at:      # занять процессор дольше дедлайна (тест, не система)
            pass
        check_deadline()
        return 'never'

    @atomic_operation('ops.busy')
    def busy_atomic(self, seconds):
        stop_at = world.monotonic() + seconds
        while world.monotonic() < stop_at:
            pass
        return 'busy'


SUBSYSTEMS = (('lock', __import__('kernel.lock', fromlist=['KernelLock']).KernelLock),
              ('acts', __import__('kernel.acts.manager', fromlist=['KernelExternalActsManager']).KernelExternalActsManager), 
              ('notifications', __import__('kernel.notifications', fromlist=['KernelNotifications']).KernelNotifications),
              ('ops', Ops))


class PostfixGateTest(KernelContractCase):
    def test_decorator_refuses_a_name_without_atomic_postfix(self):
        """Имя без `_atomic` под `@atomic_operation` — ошибка при импорте (декорировании)."""
        with self.assertRaises(AtomicPostfixError):
            @atomic_operation('x')
            def do_thing(self):
                return 1

    def test_long_decorator_refuses_a_plain_atomic_name(self):
        with self.assertRaises(AtomicPostfixError):
            @long_atomic_operation('x', deadline=1.0)
            def do_thing_atomic(self):
                return 1
        with self.assertRaises(AtomicPostfixError):
            @atomic_operation('x')
            def do_thing_long_atomic(self):
                return 1

    def test_atomic_method_without_decorator_fails_at_class_creation(self):
        """Метод `*_atomic` подсистемы без декоратора — ошибка при создании класса (импорт падает)."""
        with self.assertRaises(AtomicPostfixError):
            class Bad(KernelSubsystem):
                def naked_atomic(self):
                    return 1
        with self.assertRaises(AtomicPostfixError):
            class BadLong(KernelSubsystem):
                def naked_long_atomic(self):
                    return 1


class ReentryAndRestoreTest(KernelContractCase):
    def test_same_thread_reenters_without_waiting_and_restores_name(self):
        """Повторный вход того же потока — без ожидания; имя операции восстановлено при выходе."""
        kernel = self.make_kernel(subsystems=SUBSYSTEMS)
        ops = kernel.subsystem('ops')
        self.assertIsNone(kernel.lock.current_operation())
        self.assertFalse(in_atomic_operation())
        self.assertEqual(ops.outer_atomic(), 'outer')
        self.assertEqual(ops.seen, [('outer-before', 'ops.outer', True), ('inner', 'ops.inner', True),
                                    ('outer-after', 'ops.outer', True)])
        self.assertIsNone(kernel.lock.current_operation())
        self.assertFalse(in_atomic_operation())
        self.assertFalse(kernel.lock.is_held_by_current_context())

    def test_foreign_thread_waits_by_rule_3_and_names_the_holder(self):
        """Чужой поток ждёт по Правилу 3 и падает с именем операции-держателя при `sanity` = «нет»."""
        kernel = self.make_kernel(subsystems=SUBSYSTEMS)
        ops = kernel.subsystem('ops')
        started, release = ManualResetEvent(name='started'), ManualResetEvent(name='release')
        holder = spawn_thread(ops.holding_atomic, args=(started, release), sanity=deadline_sanity(), name='holder')
        started.wait(deadline_sanity(), QUANTUM)
        try:
            with self.assertRaises(WaitExhaustedError) as caught:
                with kernel.lock.held('ops.probe', lambda: False, QUANTUM):
                    pass
            self.assertIn('ops.holding', str(caught.exception))
            name, held = kernel.lock.current_operation()
            self.assertEqual(name, 'ops.holding')
            self.assertGreaterEqual(held, 0.0)
        finally:
            release.set()
            self.assertEqual(holder.result(deadline_sanity(), QUANTUM), 'held')

    def test_exception_in_body_resets_flag_name_and_lock(self):
        """Исключение в теле → флаг снят, имя восстановлено, замок отпущен (`finally`)."""
        kernel = self.make_kernel(subsystems=SUBSYSTEMS)
        ops = kernel.subsystem('ops')
        with self.assertRaises(KeyError):
            ops.failing_atomic()
        self.assertFalse(in_atomic_operation())
        self.assertIsNone(kernel.lock.current_operation())
        self.assertFalse(kernel.lock.is_held_by_current_context())
        self.assertEqual(ops.inner_atomic(), 'inner')


class LongAtomicTest(KernelContractCase):
    def test_check_deadline_raises_after_deadline(self):
        kernel = self.make_kernel(subsystems=SUBSYSTEMS)
        with self.assertRaises(OperationDeadlineError) as caught:
            kernel.subsystem('ops').slow_long_atomic()
        self.assertIn('ops.slow', str(caught.exception))
        self.assertFalse(kernel.lock.is_held_by_current_context())

    def test_check_deadline_outside_long_atomic_is_an_error(self):
        with self.assertRaises(RuntimeError):
            check_deadline()


class LongHoldGuardTest(KernelContractCase):
    def test_holding_longer_than_threshold_warns_with_operation_name(self):
        """Сторож долгого удержания: операция держит замок дольше порога → WARNING с именем; не ошибка."""
        kernel = self.make_kernel(settings=settings(long_hold_threshold=0.002), subsystems=SUBSYSTEMS)
        ops = kernel.subsystem('ops')
        self.assertEqual(ops.busy_atomic(0.01), 'busy')
        # Порог 2 мс: под нагрузкой его по праву превышает и чужая операция (сборка ядра) — считаются только свои.
        warnings = [e for e in kernel.notifications.ring_snapshot()
                    if e.code == 'kernel.lock.long_hold' and 'ops.busy' in str(e.payload)]
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0].severity, 'WARNING')

    def test_short_hold_is_silent(self):
        kernel = self.make_kernel(settings=settings(long_hold_threshold=0.5), subsystems=SUBSYSTEMS)
        kernel.subsystem('ops').inner_atomic()
        self.assertEqual([e for e in kernel.notifications.ring_snapshot() if e.code == 'kernel.lock.long_hold'], [])

    def test_release_mode_does_not_measure(self):
        """Режим `off` (арх 040 §2): замок не меряет — ни оповещения, ни вызовов акта часов; `current_operation`
        отдаёт `None` вместо секунд."""
        kernel = self.make_kernel(settings=settings(long_hold_threshold=0.002, debug='off'), subsystems=SUBSYSTEMS)
        ops = kernel.subsystem('ops')
        calls_before = kernel.acts.debug_snapshot()['calls']
        self.assertEqual(ops.busy_atomic(0.01), 'busy')
        self.assertEqual([e for e in kernel.notifications.ring_snapshot() if e.code == 'kernel.lock.long_hold'], [])
        self.assertEqual(ops.observe_atomic()[1], None)
        # Единственные вызовы актов внутри — метка времени оповещений (их здесь нет): счётчик не растёт.
        self.assertEqual(kernel.acts.debug_snapshot()['calls'], calls_before)

    def test_debug_mode_measures_with_the_clock_act(self):
        """В отладочных режимах тики берутся актом монотонных часов через конвейер: счётчик вызовов растёт."""
        kernel = self.make_kernel(settings=settings(long_hold_threshold=0.5), subsystems=SUBSYSTEMS)
        calls_before = kernel.acts.debug_snapshot()['calls']
        kernel.subsystem('ops').inner_atomic()
        self.assertGreaterEqual(kernel.acts.debug_snapshot()['calls'], calls_before + 2)
