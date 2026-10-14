# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 6.14 (вердикт 2.8; решение архитектора к отчёту 1.15ж, вопрос 2): операция класса `_long_atomic`
зовётся изнутри другой `_long_atomic` — один случай вложения; внутренняя живёт по меньшему из двух сроков (свой и
остаток внешней) и не переживает внешнюю. Из `_atomic` и из синхронного обработчика `_long_atomic` — по-прежнему
отказ гейта З-10."""
from kernel.lock import (KernelGateError, KernelLock, OperationDeadlineError, atomic_operation, check_deadline,
                         long_atomic_operation, sync_handler_scope)
from kernel.notifications import KernelNotifications
from kernel.subsystem import KernelSubsystem
from tests._support import world
from tests.contract.kernel.kernel_lock_and_context._support import KernelContractCase

#: Срок внешней операции — короткий, внутренней — заведомо длинный: внутренняя обязана жить по внешнему.
OUTER_DEADLINE = 0.0905
INNER_DEADLINE = 19.92


class Ops(KernelSubsystem):
    def __init__(self, kernel):
        super().__init__(kernel, 'ops')

    @long_atomic_operation('ops.inner_long', deadline=INNER_DEADLINE)
    def inner_long_atomic(self, spin=0.0):
        stop_at = world.monotonic() + spin
        while world.monotonic() < stop_at:     # занять процессор (тест, не система)
            pass
        check_deadline()
        return 'inner'

    @long_atomic_operation('ops.outer_long', deadline=OUTER_DEADLINE)
    def outer_long_atomic(self, spin=0.0):
        return self.inner_long_atomic(spin)

    @long_atomic_operation('ops.roomy_long', deadline=INNER_DEADLINE)
    def roomy_long_atomic(self):
        return self.inner_long_atomic()

    @long_atomic_operation('ops.handler_long', deadline=INNER_DEADLINE)
    def handler_long_atomic(self):
        with sync_handler_scope('watcher.on_change'):     # синхронный обработчик внутри долгой операции
            return self.inner_long_atomic()

    @atomic_operation('ops.short')
    def short_atomic(self):
        return self.inner_long_atomic()


SUBSYSTEMS = (('lock', KernelLock), ('acts', __import__('kernel.acts.manager', fromlist=['KernelExternalActsManager']).KernelExternalActsManager), ('notifications', KernelNotifications), ('ops', Ops))


class NestedLongAtomicTest(KernelContractCase):
    def test_long_atomic_inside_long_atomic_is_allowed(self):
        ops = self.make_kernel(subsystems=SUBSYSTEMS).subsystem('ops')
        self.assertEqual(ops.roomy_long_atomic(), 'inner')

    def test_the_inner_one_lives_by_the_outer_deadline(self):
        ops = self.make_kernel(subsystems=SUBSYSTEMS).subsystem('ops')
        with self.assertRaises(OperationDeadlineError):
            ops.outer_long_atomic(spin=OUTER_DEADLINE * 2)
        self.assertEqual(ops.outer_long_atomic(), 'inner', 'в пределах внешнего срока — успех')

    def test_long_atomic_inside_atomic_is_still_refused(self):
        kernel = self.make_kernel(subsystems=SUBSYSTEMS)
        with self.assertRaises(KernelGateError) as caught:
            kernel.subsystem('ops').short_atomic()
        self.assertIn('ops.short', str(caught.exception))
        self.assertFalse(kernel.lock.is_held_by_current_context())

    def test_long_atomic_from_a_sync_handler_inside_long_atomic_is_refused(self):
        kernel = self.make_kernel(subsystems=SUBSYSTEMS)
        with self.assertRaises(KernelGateError) as caught:
            kernel.subsystem('ops').handler_long_atomic()
        self.assertIn('watcher.on_change', str(caught.exception))
        self.assertFalse(kernel.lock.is_held_by_current_context())
