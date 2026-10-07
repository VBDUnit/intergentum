# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.13 §4 п.7: публичные функции — класс совпал → вызов с кадром `public_function`; не совпал → ошибка;
лжецы о классе — гейт З-10; гейты регистрации; модуль не загружен; снятие владельцем; исключения пролетают."""
from kernel.action_context import FRAME_PUBLIC_FUNCTION
from kernel.atomic import KernelGateError
from kernel.modules import (FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC, ModuleNotLoadedError,
                            PublicFunctionClassError, PublicFunctionNotFoundError, PublicFunctionRegistrationError)
from tests.contract.kernel.modules_manager._support import ModulesAsyncContractCase, as_module, module_state


def _seen_frames(ctx):
    return ctx.kernel_get_action_context_atomic()


class PublicFunctionsTest(ModulesAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_modules_kernel()
        self.load(self.kernel, 'public_api')
        self.caller = module_state('caller_demo').CTX
        self.owner = module_state('public_demo').CTX

    def test_listing_declares_class_and_signature(self):
        functions = {f.name: f for f in self.caller.kernel_get_module_public_functions_atomic('public_demo')}
        self.assertEqual(functions['add_fast'].function_class, FUNCTION_ATOMIC)
        self.assertEqual(functions['add_slow'].function_class, FUNCTION_NON_ATOMIC)
        self.assertEqual(functions['add_async'].function_class, FUNCTION_ASYNC)
        self.assertEqual(functions['add_fast'].signature, '(a, b)')
        self.assertEqual(functions['add_fast'].description, 'сложить быстро')
        self.assertEqual(functions['add_fast'].module, 'public_demo')

    async def test_matching_class_calls_through_with_a_frame(self):
        self.assertTrue(self.caller.kernel_module_exists_atomic('public_demo'))
        self.assertEqual(self.caller.kernel_call_module_function_atomic('public_demo', 'add_fast', 1, 2), 3)
        self.assertEqual(self.caller.kernel_call_module_function_non_atomic('public_demo', 'add_slow', 1, b=2), 3)
        self.assertEqual(await self.caller.kernel_call_module_function_async('public_demo', 'add_async', 2, 3), 5)

    def test_frame_names_the_callee(self):
        frames = []
        self.owner.kernel_register_public_function_atomic(
            'who', lambda: frames.extend(self.owner.kernel_get_action_context_atomic()), 'кадры', FUNCTION_ATOMIC)
        self.caller.kernel_call_module_function_atomic('public_demo', 'who')
        public = [f for f in frames if f.kind == FRAME_PUBLIC_FUNCTION]
        self.assertEqual((public[-1].module, public[-1].entity), ('public_demo', 'who'))

    async def test_class_mismatch_is_an_error(self):
        with self.assertRaises(PublicFunctionClassError):
            self.caller.kernel_call_module_function_atomic('public_demo', 'add_slow', 1, 2)
        with self.assertRaises(PublicFunctionClassError):
            self.caller.kernel_call_module_function_non_atomic('public_demo', 'add_async', 1, 2)
        with self.assertRaises(PublicFunctionClassError):
            await self.caller.kernel_call_module_function_async('public_demo', 'add_fast', 1, 2)

    def test_atomic_liar_with_an_act_inside_hits_the_gate(self):
        with self.assertRaises(KernelGateError):
            self.caller.kernel_call_module_function_atomic('public_demo', 'fast_with_act', '/nowhere')

    def test_async_door_from_under_the_lock_hits_the_gate(self):
        with self.assertRaises(KernelGateError):
            self.caller.kernel_call_module_function_atomic('public_demo', 'calls_async_from_atomic', 'add_async')

    def test_registration_gates(self):
        def plain(x):
            return x

        async def coro(x):
            return x

        with self.assertRaises(PublicFunctionRegistrationError):
            self.owner.kernel_register_public_function_atomic('kernel_x', plain, 'd', FUNCTION_ATOMIC)
        with self.assertRaises(PublicFunctionRegistrationError):
            self.owner.kernel_register_public_function_atomic('Kernel', plain, 'd', FUNCTION_ATOMIC)
        with self.assertRaises(PublicFunctionRegistrationError):
            self.owner.kernel_register_public_function_atomic('coro_as_atomic', coro, 'd', FUNCTION_ATOMIC)
        with self.assertRaises(PublicFunctionRegistrationError):
            self.owner.kernel_register_public_function_atomic('plain_as_async', plain, 'd', FUNCTION_ASYNC)
        with self.assertRaises(PublicFunctionRegistrationError):
            self.owner.kernel_register_public_function_atomic('add_fast', plain, 'd', FUNCTION_ATOMIC)
        with self.assertRaises(PublicFunctionRegistrationError):
            self.owner.kernel_register_public_function_atomic('no_desc', plain, '', FUNCTION_ATOMIC)
        with self.assertRaises(PublicFunctionRegistrationError):
            self.owner.kernel_register_public_function_atomic('bad_class', plain, 'd', 'fast')

    def test_unknown_module_or_function(self):
        self.assertFalse(self.caller.kernel_module_exists_atomic('ghost'))
        with self.assertRaises(ModuleNotLoadedError):
            self.caller.kernel_call_module_function_atomic('ghost', 'add_fast', 1, 2)
        with self.assertRaises(ModuleNotLoadedError):
            self.caller.kernel_get_module_public_functions_atomic('ghost')
        with self.assertRaises(PublicFunctionNotFoundError):
            self.caller.kernel_call_module_function_atomic('public_demo', 'nope', 1, 2)

    def test_only_the_owner_unregisters(self):
        with self.assertRaises(PublicFunctionNotFoundError):
            self.caller.kernel_unregister_public_function_atomic('add_fast')
        self.assertTrue(self.owner.kernel_unregister_public_function_atomic('add_fast'))
        self.assertFalse(self.owner.kernel_unregister_public_function_atomic('add_fast'))
        with self.assertRaises(PublicFunctionNotFoundError):
            self.caller.kernel_call_module_function_atomic('public_demo', 'add_fast', 1, 2)

    def test_exceptions_fly_through(self):
        self.owner.kernel_register_public_function_atomic('boom', _boom, 'падает', FUNCTION_NON_ATOMIC)
        with self.assertRaises(ZeroDivisionError):
            self.caller.kernel_call_module_function_non_atomic('public_demo', 'boom')

    def test_call_without_a_module_frame_is_the_kernel(self):
        with as_module(None):
            self.assertEqual(self.kernel.modules.kernel_call_module_function_atomic('public_demo', 'add_fast', 1, 1), 2)


def _boom():
    return 1 / 0
