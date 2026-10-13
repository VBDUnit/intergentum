# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Два комплекта тел эффектора и «попытаться синхронно» (вердикт архитектора, заход 1.11г). Чтение чанка — попытка
синхронно либо асинхронно, поэтому и эффектор, и цепочка умеют только «попытаться синхронно» (`try_invoke`,
`try_run`, `try_iterate` → `(удалось, результат)`) и «выполнить асинхронно». Автор пишет синхронное тело, асинхронное
или оба: синхронная попытка идёт синхронным телом, асинхронный запуск — асинхронным, а без него — синхронным;
синхронное тело, которому тела чанка нет в памяти, отказывает (`SyncAttemptRefusedError`): при попытке это
штатное «не удалось», при асинхронном запуске без второго тела — ошибка с подсказкой. Синхронная попытка цепочки
— только целиком: отказ посреди потока отдаёт «не удалось», а не половину."""
from kernel.multimodal import (EXECUTION_BOTH, EXECUTION_IN_PROCESS_ONLY, EXECUTION_POOL_ONLY, Analyzer,
                               EffectorExecutionError, EffectorRegistrationError, Processor, SyncAttemptRefusedError,
                               read_all_or_refuse)
from tests.contract.kernel.multimodal_manager import bodies, samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, within
from tests.contract.kernel.transport_075._support import payload

RAW = ('test/raw',)


class TwoBodiesTest(MultimodalAsyncCase):
    def reverse(self, kernel, name='processor_test_reverse', **kwargs):
        kwargs.setdefault('session', bodies.SyncReverse)
        return self.register(kernel, Processor(name=name, types=RAW, **kwargs, max_duration=9.05))

    async def cold(self, kernel):
        return await self.cold_chunk(kernel, type_hint='test/raw')

    def setUp(self):
        super().setUp()
        bodies.CALLS.clear()

    # --- гейты ---

    async def test_passport_declares_one_body_or_both(self):
        kernel = self.make_kernel()
        only_sync = self.reverse(kernel, 'processor_test_onlysync')
        only_async = self.reverse(kernel, 'processor_test_onlyasync', session=bodies.AsyncReverse)
        both = self.reverse(kernel, 'processor_test_both', session=bodies.SyncReverse, async_session=bodies.AsyncReverse)
        self.assertTrue(only_sync.can_run_sync())
        self.assertFalse(only_async.can_run_sync())
        self.assertTrue(both.can_run_sync())
        self.assertFalse(hasattr(only_sync, 'invoke'), 'синхронного «выполнить» нет — только попытка')
        with self.assertRaises(EffectorRegistrationError):
            self.reverse(kernel, 'processor_test_twoasync', session=bodies.AsyncReverse, async_session=bodies.AsyncReverse)
        with self.assertRaises(EffectorRegistrationError):
            self.reverse(kernel, 'processor_test_syncassecond', async_session=bodies.SyncReverse)
        with self.assertRaises(EffectorRegistrationError):
            self.reverse(kernel, 'processor_test_mixed', async_session=samples.Mixed)

    # --- попытка синхронно ---

    async def test_try_invoke_succeeds_on_a_body_in_memory_and_refuses_on_a_cold_one(self):
        kernel = self.make_kernel()
        reverse = self.reverse(kernel)
        hot = self.hot_chunk(kernel, b'abc', type_hint='test/raw')
        ok, result = reverse.try_invoke(hot)
        self.assertTrue(ok)
        self.assertEqual(bytes(result.try_read_all_atomic()), b'cba')
        cold = await self.cold(kernel)
        ok, result = reverse.try_invoke(cold)
        self.assertEqual((ok, result), (False, None), 'тела нет в памяти — честное «не удалось», не исключение')
        self.assertEqual(bodies.CALLS, ['SyncReverse', 'SyncReverse'])
        self.assertFalse(kernel.multimodal._running(reverse), 'после отказа эффектор не считается работающим')

    async def test_try_invoke_refuses_without_running_when_there_is_no_sync_body_or_the_place_is_the_pool(self):
        kernel = self.make_kernel()
        only_async = self.reverse(kernel, 'processor_test_onlyasync', session=bodies.AsyncReverse)
        pooled = self.reverse(kernel, 'processor_test_pooled', execution=EXECUTION_POOL_ONLY)
        either = self.reverse(kernel, 'processor_test_either', execution=EXECUTION_BOTH)
        hot = self.hot_chunk(kernel, b'abc', type_hint='test/raw')
        self.assertEqual(only_async.try_invoke(hot), (False, None))
        self.assertEqual(pooled.try_invoke(hot), (False, None))
        self.assertEqual(either.try_invoke(hot, preferred_execution='pool'), (False, None))
        self.assertTrue(either.try_invoke(hot)[0])
        self.assertEqual(bodies.CALLS, ['SyncReverse'], 'без синхронного тела и в пуле попытка ничего не запускает')

    async def test_sync_session_refusal_mid_stream_is_the_exception_itself(self):
        """У синхронного сеанса (`with effector.session(...)`) отказ посреди потока — исключение попытки: вызывающий
        идёт асинхронно; «целиком» делает цепочка."""
        kernel = self.make_kernel()
        stream = self.register(kernel, Processor(name='processor_test_stream', types=RAW, output_stream=True,
                                                 session=bodies.SyncRefusingStream, max_duration=9.05))
        hot = self.hot_chunk(kernel, b'abc', type_hint='test/raw')
        with stream.session(hot) as session:
            self.assertEqual(bytes(next(session).try_read_all_atomic()), b'first')
            with self.assertRaises(SyncAttemptRefusedError):
                next(session)
        self.assertFalse(kernel.multimodal._running(stream))

    # --- асинхронный запуск ---

    async def test_async_run_uses_the_async_body_when_there_is_one_and_the_sync_one_otherwise(self):
        kernel = self.make_kernel()
        both = self.reverse(kernel, 'processor_test_both', async_session=bodies.AsyncReverse)
        only_sync = self.reverse(kernel, 'processor_test_onlysync')
        cold = await self.cold(kernel)
        result = await within(both.invoke_async(cold))
        self.assertEqual(bytes(await result.read_all_async()), payload(cold.size)[::-1])
        hot = self.hot_chunk(kernel, b'abc', type_hint='test/raw')
        self.assertEqual(bytes((await within(only_sync.invoke_async(hot))).try_read_all_atomic()), b'cba')
        self.assertEqual(bodies.CALLS, ['AsyncReverse', 'SyncReverse'])

    async def test_async_run_of_a_sync_only_body_on_a_cold_chunk_is_an_error_with_advice(self):
        kernel = self.make_kernel()
        only_sync = self.reverse(kernel, 'processor_test_onlysync')
        cold = await self.cold(kernel)
        with self.assertRaises(EffectorExecutionError) as caught:
            await within(only_sync.invoke_async(cold))
        text = str(caught.exception)
        self.assertIn('processor_test_onlysync', text)
        self.assertIn('асинхронно', text, 'подсказка автору: добавь асинхронное тело')
        self.assertFalse(kernel.multimodal._running(only_sync))

    async def test_in_the_pool_the_sync_body_reads_the_file_itself(self):
        """В процессе-воркере тело по ссылке на файл читается синхронно (ядра там нет, мешать некому): синхронному
        телу в пуле отказывать не из-за чего."""
        kernel = self.make_kernel(structural_file_ref_threshold=1)
        pooled = self.reverse(kernel, 'processor_test_pooled', execution=EXECUTION_POOL_ONLY)
        probe = self.register(kernel, Analyzer(name='analyzer_test_probe', input_types=RAW, session=bodies.SyncProbe,
                                               execution=EXECUTION_POOL_ONLY, max_duration=9.05))
        cold = await self.cold(kernel)
        report = await within(probe.invoke_async(cold))
        self.assertEqual(report['placement'], 'own_file', 'тело приехало ссылкой на файл')
        self.assertTrue(report['sync_read'], 'в процессе-воркере синхронная попытка читает файл')
        result = await within(pooled.invoke_async(cold))
        self.assertEqual(bytes(await result.read_all_async()), payload(cold.size)[::-1])

    async def test_in_process_pool_mode_keeps_the_kernel_rules(self):
        """Внутрипроцессный режим пула (отладка): тела читаются как в ядре — файл синхронно не читается, синхронное
        тело на ссылке отказывает, а без асинхронного тела это ошибка."""
        kernel = self.make_kernel(structural_file_ref_threshold=1, multimodal_pool_mode='in_process')
        pooled = self.reverse(kernel, 'processor_test_pooled', execution=EXECUTION_POOL_ONLY)
        both = self.reverse(kernel, 'processor_test_both', execution=EXECUTION_POOL_ONLY,
                            async_session=bodies.AsyncReverse)
        cold = await self.cold(kernel)
        with self.assertRaises(EffectorExecutionError) as caught:
            await within(pooled.invoke_async(cold))
        self.assertIn('асинхронно', str(caught.exception))
        result = await within(both.invoke_async(cold))
        self.assertEqual(bytes(await result.read_all_async()), payload(cold.size)[::-1])

    # --- функции токенов и помощник чтения ---

    async def test_token_function_treats_a_refusal_as_uncounted(self):
        kernel = self.make_kernel()
        self.register(kernel, Analyzer(name='get_test_raw_tokens', input_types=RAW, session=bodies.SyncRawTokens,
                                       max_duration=9.05))
        hot = self.hot_chunk(kernel, b'x' * 100, type_hint='test/raw')
        self.assertEqual(kernel.multimodal.kernel_get_chunk_tokens_non_atomic(hot), 10)
        cold = await self.cold(kernel)
        self.assertEqual(kernel.multimodal.kernel_get_chunk_tokens_non_atomic(cold), -1,
                         'синхронная функция токенов: тело не в памяти — «не посчитано», не ошибка')
        self.assertEqual(kernel.multimodal.kernel_get_chunk_tokens_non_atomic(cold, -7), -7)

    async def test_read_all_or_refuse_helper(self):
        kernel = self.make_kernel()
        hot = self.hot_chunk(kernel, b'abc', type_hint='test/raw')
        self.assertEqual(bytes(read_all_or_refuse(hot)), b'abc')
        self.assertEqual(read_all_or_refuse(self.text('т')), 'т', 'текст — всегда в памяти')
        with self.assertRaises(SyncAttemptRefusedError):
            read_all_or_refuse(await self.cold(kernel))

    # --- цепочка ---

    async def test_chain_try_run_and_try_iterate_are_whole_or_nothing(self):
        kernel = self.make_kernel()
        self.reverse(kernel, 'processor_test_reverse')
        self.register(kernel, Analyzer(name='analyzer_test_size', input_types=RAW, session=bodies.SyncSize,
                                       max_duration=9.05))
        self.register(kernel, Processor(name='processor_test_stream', types=RAW, output_stream=True,
                                        session=bodies.SyncRefusingStream, max_duration=9.05))
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_test_reverse', 'analyzer_test_size'))
        self.assertTrue(chain.can_run_sync())
        self.assertFalse(hasattr(chain, 'run'), 'синхронного «выполнить» у цепочки нет — только попытка')
        self.assertFalse(hasattr(chain, 'iterate'))
        hot = self.hot_chunk(kernel, b'abc', type_hint='test/raw')
        self.assertEqual(chain.try_run(hot), (True, {'value': 3}))
        cold = await self.cold(kernel)
        self.assertEqual(chain.try_run(cold), (False, None), 'первое звено отказало — вся попытка не удалась')
        with self.assertRaises(EffectorExecutionError) as caught:
            await within(chain.run_async(cold))
        self.assertIn('асинхронно', str(caught.exception), 'асинхронный запуск без второго тела — ошибка с подсказкой')
        streaming = kernel.multimodal.kernel_build_chain_atomic(('processor_test_stream', 'analyzer_test_size'))
        self.assertEqual(streaming.try_iterate(hot), (False, None),
                         'отказ на втором элементе: ни одного результата наружу — целиком или ничего')
        self.assertFalse(any(kernel.multimodal._running(e) for e in kernel.multimodal.kernel_get_effectors_atomic()))
        async_only = self.reverse(kernel, 'processor_test_onlyasync', session=bodies.AsyncReverse)
        mixed = kernel.multimodal.kernel_build_chain_atomic(('processor_test_onlyasync', 'analyzer_test_size'))
        self.assertFalse(mixed.can_run_sync())
        self.assertEqual(mixed.try_run(hot), (False, None))
        self.assertEqual(await within(mixed.run_async(cold)), {'value': cold.size})
        self.assertIsNotNone(async_only)
