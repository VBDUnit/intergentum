# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 1.10 (MM-04): вход в аренду не состоялся (пул закрыт, отмена при ожидании места по ключу) —
ошибка называет причину, а не затирает её `AttributeError`; счётчик работающих эффектора — ноль, аренды нет; цепочка
на закрытом пуле — та же ошибка исполнения."""
import asyncio

from kernel.multimodal import EXECUTION_POOL_ONLY, EffectorExecutionError
from tests._support.waiting import wait_until_async
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, within


class LeaseEntryTest(MultimodalAsyncCase):
    def _upper(self, kernel, name='processor_text_upper_pool'):
        return self.register(kernel, self.processor(name, execution=EXECUTION_POOL_ONLY))

    async def test_session_on_a_closed_pool_is_an_execution_error_with_the_cause(self):
        kernel = self.make_kernel()
        upper = self._upper(kernel)
        await within(kernel.multimodal.shutdown_pool_async())
        with self.assertRaises(EffectorExecutionError) as caught:
            async with upper.session_async(self.text('a')):
                pass
        self.assertIn('закрыт', str(caught.exception))
        self.assertEqual(kernel.multimodal._running(upper), 0, 'счётчик работающих отпущен')
        with self.assertRaises(EffectorExecutionError):
            await upper.invoke_async(self.text('a'))
        self.assertEqual(kernel.multimodal._running(upper), 0)

    async def test_chain_on_a_closed_pool_is_an_execution_error_too(self):
        kernel = self.make_kernel()
        upper = self._upper(kernel)
        chain = kernel.multimodal.kernel_build_chain_atomic((upper.name,))
        await within(kernel.multimodal.shutdown_pool_async())
        with self.assertRaises(EffectorExecutionError):
            await chain.run_async(self.text('a'))
        self.assertEqual(kernel.multimodal._running(upper), 0)

    async def test_cancelled_wait_for_the_key_leaves_no_lease_and_no_running_count(self):
        kernel = self.make_kernel(multimodal_pool_max_per_effector=1)
        upper = self._upper(kernel)
        async with upper.session_async(self.text('a')) as first:
            self.assertEqual([c.text async for c in first], ['A'])
            waiter = asyncio.ensure_future(upper.session_async(self.text('b')).__aenter__())
            self.assertTrue(await wait_until_async(lambda: kernel.multimodal._running(upper) == 2),
                            'второй сеанс вошёл в ячейку занятости и встал в ожидание места по ключу')
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            self.assertEqual(kernel.multimodal._running(upper), 1, 'работает только первый сеанс')
        self.assertEqual(kernel.multimodal._running(upper), 0)
        self.assertEqual(kernel.multimodal.pool.key_count(), 0, 'место по ключу отпущено')
        async with upper.session_async(self.text('c')) as again:
            self.assertEqual([c.text async for c in again], ['C'])
