# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пульты (ТЗ `TZ_kernel_remote_controls`; решения архитектора 23.10): объект обратного вызова, который модуль создаёт
и отдаёт аргументом публичной функции другого модуля. Класс — с декоратором `@remote_control` (методы с постфиксом
класса, `_async` ⇔ `async def`, без сериализации); пульт живёт ровно один вызов — ядро гасит его само, когда вызов
вернулся, упал или отменён; принять его можно только от создателя; один пульт — один вызов; пульт — не данные."""
import asyncio

from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.modules import (FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC, RemoteControlDeadError,
                            RemoteControlShapeError, RemoteControlTransferError, remote_control)
from tests.contract.kernel.modules_manager._support import ModulesAsyncContractCase, as_module, module_state


@remote_control
class Remote:
    def __init__(self):
        self.pressed = []

    def press_atomic(self, value):
        self.pressed.append(value)
        return value

    async def press_async(self, value):
        await asyncio.sleep(0)
        self.pressed.append(value)
        return value


class ShapeTest(ModulesAsyncContractCase):
    def test_method_without_postfix(self):
        with self.assertRaises(RemoteControlShapeError) as caught:
            @remote_control
            class Bad:
                def press(self):
                    return None
        self.assertIn('press', str(caught.exception))
        self.assertIn('060', str(caught.exception))

    def test_async_postfix_must_match(self):
        with self.assertRaises(RemoteControlShapeError):
            @remote_control
            class Bad:
                def press_async(self):
                    return None
        with self.assertRaises(RemoteControlShapeError):
            @remote_control
            class Worse:
                async def press_atomic(self):
                    return None

    def test_no_serialization(self):
        with self.assertRaises(RemoteControlShapeError):
            @remote_control
            class Bad:
                def __reduce__(self):
                    return (Bad, ())


class LifetimeTest(ModulesAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel = self.make_modules_kernel()
        self.load(self.kernel, 'public_api')
        self.caller = module_state('caller_demo').CTX
        self.owner = module_state('public_demo').CTX
        self.kept = []

    def remote(self):
        with as_module('caller_demo'):
            return Remote()

    def register(self, name, function, function_class):
        self.owner.kernel_register_public_function_atomic(name, function, 'пульт', function_class)

    async def test_alive_during_an_atomic_call_dead_after(self):
        def use(remote):
            self.kept.append(remote)
            return remote.press_atomic(1)
        self.register('use_atomic', use, FUNCTION_ATOMIC)
        remote = self.remote()
        self.assertEqual(self.caller.kernel_call_module_function_atomic('public_demo', 'use_atomic', remote), 1)
        with self.assertRaises(RemoteControlDeadError) as caught:
            self.kept[0].press_atomic(2)
        self.assertIn('caller_demo', str(caught.exception))
        self.assertIn('use_atomic', str(caught.exception))
        self.assertEqual(remote.pressed, [1])

    async def test_alive_across_awaits_of_an_async_call(self):
        async def use(remote):
            self.kept.append(remote)
            await asyncio.sleep(0)
            return await remote.press_async(5)
        self.register('use_async', use, FUNCTION_ASYNC)
        self.assertEqual(await self.caller.kernel_call_module_function_async('public_demo', 'use_async', self.remote()), 5)
        with self.assertRaises(RemoteControlDeadError):
            await self.kept[0].press_async(6)

    async def test_dead_after_an_exception(self):
        def use(remote):
            self.kept.append(remote)
            raise ValueError('сломалось')
        self.register('use_failing', use, FUNCTION_NON_ATOMIC)
        with self.assertRaises(ValueError):
            self.caller.kernel_call_module_function_non_atomic('public_demo', 'use_failing', self.remote())
        with self.assertRaises(RemoteControlDeadError):
            self.kept[0].press_atomic(1)

    async def test_dead_after_cancellation(self):
        started = asyncio.Event()

        async def use(remote):
            self.kept.append(remote)
            started.set()
            await asyncio.sleep(3600)
        self.register('use_forever', use, FUNCTION_ASYNC)
        task = asyncio.ensure_future(self.caller.kernel_call_module_function_async('public_demo', 'use_forever',
                                                                                 self.remote()))
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        with self.assertRaises(RemoteControlDeadError):
            self.kept[0].press_atomic(1)

    async def test_inside_containers_too(self):
        def use(holder):
            self.kept.append(holder['remote'])
            return holder['remote'].press_atomic(3)
        self.register('use_nested', use, FUNCTION_ATOMIC)
        self.caller.kernel_call_module_function_atomic('public_demo', 'use_nested', {'remote': self.remote()})
        with self.assertRaises(RemoteControlDeadError):
            self.kept[0].press_atomic(4)

    async def test_only_from_its_creator(self):
        def sink(remote):
            return remote.press_atomic(9)
        self.caller.kernel_register_public_function_atomic('sink', sink, 'приёмник', FUNCTION_ATOMIC)

        def forward(remote):
            return self.owner.kernel_call_module_function_atomic('caller_demo', 'sink', remote)
        self.register('forward', forward, FUNCTION_ATOMIC)
        with self.assertRaises(RemoteControlTransferError) as caught:
            self.caller.kernel_call_module_function_atomic('public_demo', 'forward', self.remote())
        self.assertIn('public_demo', str(caught.exception))

    async def test_one_remote_one_call(self):
        self.register('use_once', lambda remote: remote.press_atomic(1), FUNCTION_ATOMIC)
        remote = self.remote()
        self.caller.kernel_call_module_function_atomic('public_demo', 'use_once', remote)
        with self.assertRaises(RemoteControlTransferError):
            self.caller.kernel_call_module_function_atomic('public_demo', 'use_once', remote)

    async def test_not_data(self):
        message = Message((TextChunk('x'),))
        with as_module('caller_demo'), self.assertRaises((TypeError, ValueError)):
            message.meta.set(AREA_GLOBAL, 'remote', self.remote())
