# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.13 §4 п.7: публичные функции — класс совпал → вызов с кадром `public_function`; не совпал → ошибка;
лжецы о классе — гейт З-10; гейты регистрации; модуль не загружен; снятие владельцем; исключения пролетают."""
import asyncio

from kernel.action_context import FRAME_PUBLIC_FUNCTION
from kernel.atomic import KernelGateError
from kernel.modules import (FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC, STATE_UNLOADED, STATE_UNLOADING,
                            ModuleNotLoadedError, ModuleUnloadingError, PublicFunctionClassError,
                            PublicFunctionNotFoundError, PublicFunctionRegistrationError)
from kernel.notifications import SEVERITY_WARNING
from tests.contract.kernel.modules_manager._support import ModulesAsyncContractCase, as_module, module_state
from tests.contract.sync._support import DEADLINE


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


class ActiveCallsTest(ModulesAsyncContractCase):
    """Счётчик живых вызовов публичных функций (вердикт к отчёту 1.13, в.3): виден в справке, выгрузка ждёт нуля в
    пределах `modules_unload_timeout`, новых вызовов после пометки «выгружается» нет, дедлайн или выключенное
    ожидание — WARNING `modules.unload_busy`."""

    def _setup(self, **overrides):
        self.kernel = self.make_modules_kernel(**overrides)
        self.load(self.kernel, 'public_api')
        self.owner = module_state('public_demo').CTX
        self.caller = module_state('caller_demo').CTX
        self.gate = asyncio.Event()
        self.entered = asyncio.Event()

        async def wait_gate():
            self.entered.set()
            await self.gate.wait()
            return 'done'
        self.owner.kernel_register_public_function_atomic('wait_gate', wait_gate, 'ждёт сигнала', FUNCTION_ASYNC)

    def _active(self):
        return self.kernel.modules.kernel_get_module_info_atomic('public_demo').active_public_calls

    async def test_counter_follows_the_call(self):
        self._setup()
        self.assertEqual(self._active(), 0)
        seen = []
        self.owner.kernel_register_public_function_atomic('peek', lambda: seen.append(self._active()), 'смотрит',
                                                          FUNCTION_NON_ATOMIC)
        self.caller.kernel_call_module_function_non_atomic('public_demo', 'peek')
        self.assertEqual(seen, [1])
        self.assertEqual(self._active(), 0)
        self.owner.kernel_register_public_function_atomic('boom', _boom, 'падает', FUNCTION_NON_ATOMIC)
        with self.assertRaises(ZeroDivisionError):
            self.caller.kernel_call_module_function_non_atomic('public_demo', 'boom')
        self.assertEqual(self._active(), 0, 'исключение тела не теряет декремент')
        task = asyncio.ensure_future(self.caller.kernel_call_module_function_async('public_demo', 'wait_gate'))
        await asyncio.wait_for(self.entered.wait(), DEADLINE)
        self.assertEqual(self._active(), 1)
        self.gate.set()
        self.assertEqual(await asyncio.wait_for(task, DEADLINE), 'done')
        self.assertEqual(self._active(), 0)

    async def test_unload_waits_for_live_calls_and_refuses_new_ones(self):
        self._setup()
        task = asyncio.ensure_future(self.caller.kernel_call_module_function_async('public_demo', 'wait_gate'))
        await asyncio.wait_for(self.entered.wait(), DEADLINE)
        shutdown = asyncio.ensure_future(self.kernel.kernel_shutdown_async())
        for _ in range(50):
            await asyncio.sleep(0.01)
            if self.kernel.modules.kernel_get_module_info_atomic('public_demo').state == STATE_UNLOADING:
                break
        self.assertEqual(self.kernel.modules.kernel_get_module_info_atomic('public_demo').state, STATE_UNLOADING)
        self.assertFalse(shutdown.done(), 'выгрузка ждёт живой вызов')
        with self.assertRaises(ModuleUnloadingError):
            self.kernel.modules.kernel_call_module_function_atomic('public_demo', 'add_fast', 1, 2)
        with self.assertRaises(ModuleUnloadingError):
            await self.kernel.modules.kernel_call_module_function_async('public_demo', 'wait_gate')
        self.assertEqual(self._active(), 1, 'отказанные вызовы счётчик не трогают')
        self.gate.set()
        self.assertEqual(await asyncio.wait_for(task, DEADLINE), 'done')
        await asyncio.wait_for(shutdown, DEADLINE)
        self.assertEqual(self.notifications(self.kernel, 'modules.unload_busy'), ())
        self.assertEqual(self._active(), 0)

    async def test_deadline_warns_and_unloads_anyway(self):
        self._setup(modules_unload_timeout=0.1)
        task = asyncio.ensure_future(self.caller.kernel_call_module_function_async('public_demo', 'wait_gate'))
        await asyncio.wait_for(self.entered.wait(), DEADLINE)
        await asyncio.wait_for(self.kernel.kernel_shutdown_async(), DEADLINE)
        warnings = self.notifications(self.kernel, 'modules.unload_busy', SEVERITY_WARNING)
        self.assertEqual(len(warnings), 1)
        self.assertIn('дедлайн', warnings[0].payload)
        self.assertEqual(self.kernel.modules.kernel_get_module_info_atomic('public_demo').state, STATE_UNLOADED)
        self.gate.set()
        self.assertEqual(await asyncio.wait_for(task, DEADLINE), 'done', 'живой вызов дорабатывает сам')
        self.assertEqual(self._active(), 0)

    async def test_waiting_can_be_switched_off(self):
        self._setup(modules_unload_wait_public_calls=False)
        task = asyncio.ensure_future(self.caller.kernel_call_module_function_async('public_demo', 'wait_gate'))
        await asyncio.wait_for(self.entered.wait(), DEADLINE)
        started = self.kernel.settings.modules_unload_timeout
        await asyncio.wait_for(self.kernel.kernel_shutdown_async(), min(DEADLINE, started / 2))
        warnings = self.notifications(self.kernel, 'modules.unload_busy', SEVERITY_WARNING)
        self.assertEqual(len(warnings), 1)
        self.assertIn('выключено', warnings[0].payload)
        self.gate.set()
        await asyncio.wait_for(task, DEADLINE)
