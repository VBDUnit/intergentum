# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §1 п.2–9, §2.4: исполнение эффектора — сеанс (`invoke` = одна итерация, `setup` между `next`, разовый
базовый класс, поток в обе стороны), синхронность, место исполнения (в процессе и в пуле), отказы с текстом из
воркера, лимит на эффектор, код внешней среды не импортируется процессом системы."""
import asyncio
import os
import sys

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.multimodal import (EXECUTION_BOTH, EXECUTION_POOL_ONLY, PREFER_IN_PROCESS, PREFER_POOL, Analyzer,
                               EffectorExecutionError, ExternalClass, Field, Processor)
from kernel.notifications import SEVERITY_INFO
from tests._support import world, worker_gates
from tests._support.waiting import wait_until_async
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module, within
from tests.contract.kernel.transport_075._support import payload


class SessionTest(MultimodalAsyncCase):
    async def test_invoke_is_one_iteration_with_parameters(self):
        kernel = self.make_kernel()
        upper = self.register(kernel, self.processor())
        self.assertTrue(upper.can_run_sync())
        ok, result = upper.try_invoke(self.text('abc'), {'suffix': '!'})
        self.assertTrue(ok)
        self.assertIsInstance(result, TextChunk)
        self.assertEqual(result.text, 'ABC!')
        self.assertEqual((await within(upper.invoke_async(self.text('x')))).text, 'X', 'умолчание параметра')

    async def test_parameters_are_checked(self):
        kernel = self.make_kernel()
        upper = self.register(kernel, self.processor())
        with self.assertRaises(EffectorExecutionError):
            upper.try_invoke(self.text('abc'), {'sufix': '!'})            # опечатка — неизвестный параметр
        with self.assertRaises(EffectorExecutionError):
            upper.try_invoke(self.text('abc'), {'suffix': 5})

    async def test_input_type_is_checked(self):
        kernel = self.make_kernel()
        upper = self.register(kernel, self.processor())
        with self.assertRaises(EffectorExecutionError):
            upper.try_invoke(self.text('abc', hint='text/markdown'))

    async def test_iterating_session_with_setup_as_seek(self):
        kernel = self.make_kernel()
        frames = self.register(kernel, Processor(name='processor_text_frames', session=samples.Frames,
                                                 types=('text/plain',), output_stream=True,
                                                 parameters=(Field('start', 'int', default=0),), max_duration=9.05))
        with frames.session(self.text('5')) as session:
            first = next(session)
            session.setup({'start': 3})
            rest = [chunk.text for chunk in session]
        self.assertEqual(first.text, 'кадр 0')
        self.assertEqual(rest, ['кадр 3', 'кадр 4'])

    async def test_stream_input_session(self):
        kernel = self.make_kernel()
        concat = self.register(kernel, Processor(name='processor_text_join', session=samples.Concat,
                                                 types=('text/plain',), input_stream=True, max_duration=9.05))
        async with concat.session_async() as session:
            for part in ('a', 'b', 'c'):
                self.assertEqual(await session.feed_async(self.text(part)), [])
            self.assertEqual([c.text for c in await session.finish_async()], ['abc'])

    async def test_async_session_runs_only_async(self):
        kernel = self.make_kernel()
        counter = self.register(kernel, Processor(name='processor_text_count', session=samples.AsyncCounter,
                                                  types=('text/plain',), output_stream=True, max_duration=9.05))
        self.assertFalse(counter.can_run_sync())
        self.assertTrue(counter.can_run_async())
        with self.assertRaises(EffectorExecutionError):
            counter.session(self.text('-'))
        async with counter.session_async(self.text('-')) as session:
            self.assertEqual([c.text async for c in session], ['1', '0'])

    async def test_pool_effector_is_never_sync(self):
        kernel = self.make_kernel()
        decoder = self.register(kernel, self.decoder())
        self.assertFalse(decoder.can_run_sync())
        self.assertEqual(decoder.try_invoke(self.text('x', hint='test/packed')), (False, None),
                         'пуловый: попытка синхронно — честное «не удалось», ничего не запускается')


class PoolExecutionTest(MultimodalAsyncCase):
    def packed(self, kernel, data=b'abc'):
        return self.hot_chunk(kernel, data, type_hint='test/packed')

    async def test_codec_runs_in_a_worker_and_returns_kernel_chunks(self):
        kernel = self.make_kernel()
        decoder = self.register(kernel, self.decoder())
        source = self.packed(kernel, b'hello')
        result = await within(decoder.invoke_async(source))
        self.assertIsInstance(result, BinaryChunk, 'результат — чанк ядра')
        self.assertEqual(bytes(result.try_read_all()), b'olleh')
        self.assertEqual(result.type_hint, 'test/raw')
        self.assertEqual(bytes(source.try_read_all()), b'hello', 'вход байт-в-байт прежний')

    async def test_both_follows_preference_and_only_ignores_it_with_info(self):
        kernel = self.make_kernel()
        where = self.register(kernel, self.analyzer('analyzer_test_pid', session=samples.PidAnalyzer,
                                                    execution=EXECUTION_BOTH))
        raw = self.hot_chunk(kernel, b'x', type_hint='test/raw')
        self.assertEqual((await within(where.invoke_async(raw)))['value'], world.getpid(), 'умолчание — в процессе')
        self.assertNotEqual((await within(where.invoke_async(raw, preferred_execution=PREFER_POOL)))['value'],
                            world.getpid())
        only = self.register(kernel, self.analyzer('analyzer_test_pidpool', session=samples.PidAnalyzer,
                                                   execution=EXECUTION_POOL_ONLY))
        self.assertNotEqual((await within(only.invoke_async(raw, preferred_execution=PREFER_IN_PROCESS)))['value'],
                            world.getpid(), 'пуловый — в пуле при любом желании')
        infos = [n for n in kernel.notifications.ring_snapshot()
                 if n.code == 'multimodal.preferred_execution_ignored' and n.severity == SEVERITY_INFO]
        self.assertEqual(len(infos), 1)

    async def test_large_chunk_travels_by_reference(self):
        kernel = self.make_kernel(structural_file_ref_threshold=512)    # холодный чанк опоры — 1000 байт
        where = self.register(kernel, self.analyzer('analyzer_test_pidpool', session=samples.PidAnalyzer,
                                                    execution=EXECUTION_POOL_ONLY))
        cold = await self.cold_chunk(kernel, type_hint='test/raw')
        small = self.hot_chunk(kernel, b'small', type_hint='test/raw')
        self.assertTrue((await within(where.invoke_async(cold)))['by_reference'])
        self.assertFalse((await within(where.invoke_async(small)))['by_reference'])

    async def test_exception_text_from_worker_and_worker_survives(self):
        kernel = self.make_kernel()
        failing = self.register(kernel, self.analyzer('analyzer_test_failing', session=samples.Failing,
                                                      execution=EXECUTION_POOL_ONLY))
        with self.assertRaises(EffectorExecutionError) as caught:
            await within(failing.invoke_async(self.hot_chunk(kernel, b'x', type_hint='test/raw')))
        self.assertIn('битый вход', str(caught.exception))
        self.assertIn('analyzer_test_failing', str(caught.exception))

    async def test_crash_is_an_error_and_next_call_uses_a_new_worker(self):
        kernel = self.make_kernel()
        crashing = self.register(kernel, self.analyzer('analyzer_test_crash', session=samples.Crashing,
                                                       execution=EXECUTION_POOL_ONLY))
        where = self.register(kernel, self.analyzer('analyzer_test_pidpool', session=samples.PidAnalyzer,
                                                    execution=EXECUTION_POOL_ONLY))
        raw = self.hot_chunk(kernel, b'x', type_hint='test/raw')
        with self.assertRaises(EffectorExecutionError):
            await within(crashing.invoke_async(raw))
        self.assertNotEqual((await within(where.invoke_async(raw)))['value'], world.getpid())

    async def test_per_effector_limit(self):
        """Ворота вместо окон по времени (как в `KeyLimitTest`): «один эффектор — последовательно» — журнал порядка;
        «другой эффектор — независимо» — его метка «вошёл» стоит, пока первый ещё держит ворота."""
        kernel = self.make_kernel(multimodal_pool_max_per_effector=1)
        slow = self.register(kernel, self.gated_analyzer('analyzer_test_slow'))
        other = self.register(kernel, self.gated_analyzer('analyzer_test_slower'))
        raw = self.hot_chunk(kernel, b'x', type_hint='test/raw')
        folder = self.tmp_dir()
        runs = [asyncio.ensure_future(effector.invoke_async(raw, self.gate(folder, tag)))
                for effector, tag in ((slow, 's1'), (slow, 's2'), (other, 'o'))]
        self.assertTrue(await worker_gates.wait_entered_async(folder, 'o'))
        self.assertTrue(await wait_until_async(lambda: worker_gates.is_marked(folder, 's1.in')
                                               or worker_gates.is_marked(folder, 's2.in')), 'кто-то из первого вошёл')
        entered = [tag for tag in ('s1', 's2') if worker_gates.is_marked(folder, f'{tag}.in')]
        self.assertEqual(len(entered), 1, 'второму запуску того же эффектора места нет, пока первый держит ворота')
        self.assertFalse(worker_gates.is_marked(folder, f'{entered[0]}.out'))
        self.assertFalse(worker_gates.is_marked(folder, 'o.out'), 'другой эффектор вошёл, пока первый держит: независимо')
        first = entered[0]
        second = 's2' if first == 's1' else 's1'
        for tag in ('o', first, second):
            worker_gates.open_gate(folder, tag)
        results = await within(asyncio.gather(*runs))
        self.assertEqual(sorted(r['value'] for r in results), ['o', 's1', 's2'])
        order = [line for line in worker_gates.journal(folder) if line.startswith(('s1', 's2'))]
        self.assertEqual(order, [f'{first}:in', f'{first}:out', f'{second}:in', f'{second}:out'],
                         'один эффектор — последовательно')

    async def test_iterating_pool_session_gives_first_item_before_the_end(self):
        kernel = self.make_kernel()
        endless = self.register(kernel, Processor(name='processor_text_endless', session=samples.EndlessWithWitness,
                                                  types=('text/plain',), output_stream=True,
                                                  execution=EXECUTION_POOL_ONLY, max_duration=9.05))
        with world.TemporaryDirectory() as folder:
            async with endless.session_async(self.text(os.path.join(folder, 'w'))) as session:
                first = await within(session.__anext__())
                self.assertEqual(first.text, 'первый')

    async def test_external_class_runs_in_worker_without_import_here(self):
        kernel = self.make_kernel()
        module = 'tests.contract.kernel.multimodal_manager.external_codec'
        sys.modules.pop(module, None)
        codec = self.register(kernel, Processor(name='processor_text_codec', session=ExternalClass(module, 'Codec'),
                                                types=('text/plain',), execution=EXECUTION_POOL_ONLY,
                                                max_duration=9.05))
        result = await within(codec.invoke_async(self.text('x')))
        self.assertTrue(result.text.startswith('декодировано в '))
        self.assertNotEqual(result.text, f'декодировано в {world.getpid()}')
        self.assertNotIn(module, sys.modules, 'код внешней среды процессом системы не импортирован')

    async def test_in_process_body_binary_result_becomes_kernel_chunk(self):
        kernel = self.make_kernel()
        local = self.register(kernel, Analyzer(name='analyzer_test_raw', session=samples.SizeAnalyzer,
                                               input_types=('test/raw',), max_duration=9.05))
        self.assertEqual(local.try_invoke(self.hot_chunk(kernel, b'12345', type_hint='test/raw')), (True, {'value': 5}))
        converter = self.register(kernel, Processor(name='processor_test_reverse', session=samples.FakeEncoder,
                                                    types=('test/raw',), execution=EXECUTION_BOTH, max_duration=9.05))
        with self.assertRaises(EffectorExecutionError):
            await within(converter.invoke_async(self.hot_chunk(kernel, b'ab', type_hint='test/raw')))

    async def test_in_process_detached_chunk_is_materialized(self):
        kernel = self.make_kernel()
        flip = self.register(kernel, Processor(name='processor_test_flip', session=samples.FakeEncoder,
                                               types=('test/packed',), max_duration=9.05))
        result = await within(flip.invoke_async(self.hot_chunk(kernel, b'abc', type_hint='test/packed')))
        self.assertIsInstance(result, BinaryChunk, 'бинарный чанк стороны без ядра стал чанком ядра')
        self.assertEqual(bytes(result.try_read_all()), b'cba')
