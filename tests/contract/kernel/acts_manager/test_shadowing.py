# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Затенение актов ядра и расстенение (арх 041 §3.1; навык `acts-manager` §7; ТЗ §3 п.7)."""
from kernel.acts import ActNotRegisteredError, ActProtocolError, ActRegistrationError
from tests.contract.kernel.acts_manager._support import (ASYNC, CALLS, KIND_ATOMIC, PRIVATE, ActsContractCase,
                                                         as_module, async_echo, constant_one, echo, shadow_calls_twice,
                                                         shadow_double)


def _shadow_no_original(value):
    CALLS.append('shadow_no_original')
    return -value


class ShadowingTest(ActsContractCase):
    def test_module_act_cannot_be_shadowed(self):
        kernel = self.make_acts_kernel()
        with as_module('alpha'):
            self.register(kernel, 'test.thing.read', echo)
        with as_module('beta'), self.assertRaises(ActRegistrationError) as caught:
            kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_double)
        self.assertIn('модул', str(caught.exception))

    def test_private_kernel_act_is_not_registered_for_module(self):
        kernel = self.make_acts_kernel()
        self.register(kernel, 'test.secret.read', echo, visibility=PRIVATE)       # ядро, приватный
        with as_module('alpha'), self.assertRaises(ActNotRegisteredError):
            kernel.acts.kernel_shadow_act_atomic('test.secret.read', shadow_double)

    def test_shadow_calls_original_once_and_second_shadow_is_refused(self):
        kernel = self.make_acts_kernel()
        original = self.register(kernel, 'test.thing.read', echo, categories=('read', 'local'),
                                 description='оригинал ядра')
        with as_module('alpha'):
            shadowed = kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_double)
        self.assertIs(shadowed, original)                     # тот же акт, тело другое
        self.assertEqual(shadowed.run(21).value, 42)
        self.assertEqual(CALLS, ['shadow_double', 'echo'])
        # Паспорт — от оригинала; владелец — затенитель.
        self.assertEqual((shadowed.name, shadowed.categories, shadowed.description, shadowed.sync, shadowed.kind),
                         ('test.thing.read', ('read', 'local'), 'оригинал ядра', original.sync, original.kind))
        self.assertEqual(shadowed.owner, 'alpha')
        self.assertFalse(shadowed.is_kernel_act)
        with as_module('beta'), self.assertRaises(ActRegistrationError):
            kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_double)
        # Второй вызов оригинала из тела — ошибка протокола.
        with as_module('alpha'):
            kernel.acts.kernel_unshadow_act_atomic('test.thing.read')
            kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_calls_twice)
        with self.assertRaises(ActProtocolError):
            shadowed.run(1)

    def test_unshadow_returns_original_and_unshadow_all_on_unload(self):
        kernel = self.make_acts_kernel()
        self.register(kernel, 'test.thing.read', echo)
        self.register(kernel, 'test.other.read', echo)
        with as_module('alpha'):
            kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_double)
            kernel.acts.kernel_shadow_act_atomic('test.other.read', _shadow_no_original)
        act = kernel.acts.kernel_get_act_atomic('test.thing.read')
        self.assertEqual(act.run(2).value, 4)
        with as_module('beta'), self.assertRaises(ActRegistrationError):
            kernel.acts.kernel_unshadow_act_atomic('test.thing.read')                # не затенитель
        with as_module('alpha'):
            kernel.acts.kernel_unshadow_act_atomic('test.thing.read')
        self.assertEqual(act.run(2).value, 2)
        self.assertTrue(act.is_kernel_act)
        self.assertEqual(kernel.acts.kernel_get_act_atomic('test.other.read').run(2).value, -2)
        self.assertEqual(kernel.acts.kernel_unshadow_all_of_atomic('alpha'), 1)      # выгрузка модуля
        self.assertEqual(kernel.acts.kernel_get_act_atomic('test.other.read').run(2).value, 2)
        self.assertEqual(kernel.acts.kernel_unshadow_all_of_atomic('alpha'), 0)

    def test_class_gates_for_shadow(self):
        kernel = self.make_acts_kernel()
        self.register(kernel, 'test.thing.read', echo)
        self.register(kernel, 'test.thing.count', constant_one, kind=KIND_ATOMIC)
        self.register(kernel, 'test.thing.fetch', async_echo, sync=ASYNC)
        with as_module('alpha'):
            with self.assertRaises(ActRegistrationError):
                kernel.acts.kernel_shadow_act_atomic('test.thing.read', async_echo)       # класс не совпал
            with self.assertRaises(ActRegistrationError):
                kernel.acts.kernel_shadow_act_atomic('test.thing.fetch', echo)
            # Атомарный поверх голого: оригинал звать нельзя — тело с параметром `original` отвергается.
            with self.assertRaises(ActRegistrationError):
                kernel.acts.kernel_shadow_act_atomic('test.thing.read', shadow_double, kind=KIND_ATOMIC)
            act = kernel.acts.kernel_shadow_act_atomic('test.thing.read', _shadow_no_original, kind=KIND_ATOMIC)
            self.assertEqual(act.kind, KIND_ATOMIC)
            # Атомарный поверх атомарного — с оригиналом.
            counted = kernel.acts.kernel_shadow_act_atomic('test.thing.count', shadow_double)
        self.assertEqual(counted.kind, KIND_ATOMIC)
        self.assertEqual(kernel.subsystem('probe').run_act_atomic(counted, 5).value, 10)
        self.assertEqual(kernel.subsystem('probe').run_act_atomic(act, 5).value, -5)
