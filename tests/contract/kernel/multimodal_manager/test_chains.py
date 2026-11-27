# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §1 п.21–24, §2.6: цепочка — объект, исполняется сама; звенья по осям «принимает / отдаёт» (элемент или
поток), мощность цепочки как в LINQ; исполнение ленивое; синхронно — только если все звенья могут; подряд идущие
пуловые звенья объединяются в одном воркере, и результат байт-в-байт тот же; ошибка называет звено; ручная сборка
проверяет совместимость."""
from decimal import Decimal
import contextlib
import os
import re

from kernel.events import FORM_SYNC
from kernel.notifications import SEVERITY_INFO
from kernel.multimodal import (EXECUTION_POOL_ONLY, PREFER_IN_PROCESS, Analyzer, Converter, EffectorChainError, EffectorExecutionError,
                               Field, Generator, Processor, Schema)
from kernel.workers import WORKER_ACQUIRED
from tests._support import world
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module, within

TEXT = ('text/plain',)


class ChainTest(MultimodalAsyncCase):
    def frames(self, kernel, **kwargs):
        return self.register(kernel, Processor(name='processor_text_frames', session=samples.Frames, types=TEXT,
                                               output_stream=True, parameters=(Field('start', 'int', default=0),),
                                               **kwargs, max_duration=9.05))

    def upper(self, kernel, **kwargs):
        return self.register(kernel, self.processor(**kwargs))

    def chain(self, kernel, *names):
        return kernel.multimodal.kernel_build_chain_atomic(names)

    async def test_stream_through_item_link_stays_a_stream(self):
        kernel = self.make_kernel()
        self.frames(kernel)
        self.upper(kernel)
        chain = self.chain(kernel, 'processor_text_frames', 'processor_text_upper')
        self.assertTrue(chain.output_stream, 'разовое звено над потоком — отображение')
        ok, items = chain.try_iterate(self.text('3'))
        self.assertTrue(ok)
        self.assertEqual([c.text for c in items], ['КАДР 0', 'КАДР 1', 'КАДР 2'])
        self.assertEqual([c.text async for c in chain.iterate_async(self.text('2'), {'processor_text_upper':
                                                                                    {'suffix': '!'}})],
                         ['КАДР 0!', 'КАДР 1!'])

    async def test_addressing_shared_by_all_execution_doors(self):
        kernel = self.make_kernel()
        self.frames(kernel)
        self.upper(kernel)
        item = self.chain(kernel, 'processor_text_upper', 'processor_text_upper')
        stream = self.chain(kernel, 'processor_text_frames', 'processor_text_upper')
        text = self.text('2')
        params = {'processor_text_upper': {'suffix': '!'}}
        self.assertEqual(item.try_run(text, params)[1].text, '2!!')
        self.assertEqual(item.try_run(text, {})[1].text, '2')
        for wrong in ({'suffix': '!'}, {'procssor_text_upper': {}}):
            for method in (item.try_run, stream.try_iterate, stream.iterate_async):
                with self.assertRaisesRegex(EffectorChainError, next(iter(wrong))):
                    method(text, wrong)
        for fuse in (False, True):
            with self.assertRaisesRegex(EffectorExecutionError, 'sufix'):
                await item.run_async(text, {'processor_text_upper': {'sufix': '!'}}, fuse=fuse)

    async def test_aggregator_makes_a_single_result(self):
        kernel = self.make_kernel()
        self.frames(kernel)
        self.register(kernel, Processor(name='processor_text_join', session=samples.Concat, types=TEXT,
                                        input_stream=True, max_duration=9.05))
        chain = self.chain(kernel, 'processor_text_frames', 'processor_text_join')
        self.assertFalse(chain.output_stream)
        self.assertEqual((await within(chain.run_async(self.text('3')))).text, 'кадр 0кадр 1кадр 2')
        with self.assertRaises(EffectorChainError):
            chain.try_iterate(self.text('3'))                    # одиночный результат не итерируется

    async def test_lazy_execution_takes_first_item_of_endless_stream(self):
        kernel = self.make_kernel()
        self.register(kernel, Processor(name='processor_text_endless', session=samples.EndlessWithWitness,
                                        types=TEXT, output_stream=True, max_duration=9.05))
        self.upper(kernel)
        chain = self.chain(kernel, 'processor_text_endless', 'processor_text_upper')
        with world.TemporaryDirectory() as folder:
            iterator = chain.iterate_async(self.text(os.path.join(folder, 'w')))
            self.assertEqual((await within(iterator.__anext__())).text, 'ПЕРВЫЙ')
            await iterator.aclose()

    async def test_sync_only_when_all_links_can(self):
        kernel = self.make_kernel()
        self.upper(kernel)
        self.register(kernel, Processor(name='processor_text_count', session=samples.AsyncCounter, types=TEXT,
                                        output_stream=True, max_duration=9.05))
        self.assertTrue(self.chain(kernel, 'processor_text_upper').can_run_sync())
        mixed = self.chain(kernel, 'processor_text_count', 'processor_text_upper')
        self.assertFalse(mixed.can_run_sync())
        self.assertEqual(mixed.try_iterate(self.text('-')), (False, None), 'попытка синхронно — честное «не удалось»')
        self.assertEqual([c.text async for c in mixed.iterate_async(self.text('-'))], ['1', '0'])

    async def test_error_names_the_link(self):
        kernel = self.make_kernel()
        self.upper(kernel)
        self.register(kernel, self.analyzer('analyzer_text_failing', session=samples.Failing, input_types=TEXT))
        chain = self.chain(kernel, 'processor_text_upper', 'analyzer_text_failing')
        with self.assertRaises(ValueError) as caught:
            await within(chain.run_async(self.text('x')))
        self.assertIn('битый вход', str(caught.exception))
        self.assertIn('analyzer_text_failing', ' '.join(getattr(caught.exception, '__notes__', ())),
                      'исключение тела звена несёт заметку с именем звена (тип сохранён)')

    async def test_manual_build_checks_compatibility_and_positions(self):
        kernel = self.make_kernel()
        self.upper(kernel)
        self.register(kernel, self.decoder())
        self.register(kernel, Analyzer(name='analyzer_text_describe', session=samples.Describe, input_types=TEXT,
                                       output_schema=Schema((Field('title', 'str'), Field('width', 'int'))),
                                       max_duration=9.05))
        self.register(kernel, Generator(name='generator_text_painter', session=samples.Painter, output_types=TEXT,
                                        input_schema=Schema((Field('title', 'str'), Field('width', 'float'))),
                                        max_duration=9.05))
        with self.assertRaises(EffectorChainError):
            self.chain(kernel, 'processor_text_upper', 'decoder_test_packed')        # типы не сходятся
        with self.assertRaises(EffectorChainError):
            self.chain(kernel, 'analyzer_text_describe', 'processor_text_upper')     # после анализатора — генератор
        with self.assertRaises(EffectorChainError):
            self.chain(kernel, 'processor_text_upper', 'generator_text_painter')     # генератор — первым
        chain = self.chain(kernel, 'analyzer_text_describe', 'generator_text_painter', 'processor_text_upper')
        self.assertEqual((await within(chain.run_async(self.text('ab')))).text, 'AB:2.0')
        with self.assertRaises(EffectorChainError):
            self.chain(kernel)
        with self.assertRaises(EffectorChainError):
            self.chain(kernel, 'processor_text_ghost')


class PlaceInfoTest(MultimodalAsyncCase):
    """ТЗ 1.15ж, пакет 4.13 (MM-08): «желаемое место проигнорировано» — одно INFO на звено за исполнение цепочки, не
    на каждый элемент потока; прямой вызов эффектора по-прежнему сообщает сам."""

    async def test_a_stream_through_a_pool_only_link_against_the_wish_gives_one_info(self):
        kernel = self.make_kernel()
        self.register(kernel, Processor(name='processor_text_frames', session=samples.Frames, types=TEXT,
                                        output_stream=True, parameters=(Field('start', 'int', default=0),),
                                        max_duration=9.05))
        self.register(kernel, Processor(name='processor_text_pid', session=samples.PidText, types=TEXT,
                                        execution=EXECUTION_POOL_ONLY, max_duration=9.05))
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_text_frames', 'processor_text_pid'))
        for fuse in (True, False):
            before = len(self._infos(kernel))
            items = [c.text async for c in chain.iterate_async(self.text('19'), preferred_execution=PREFER_IN_PROCESS,
                                                                 fuse=fuse)]
            self.assertEqual(len(items), 19)
            self.assertEqual(len(self._infos(kernel)) - before, 1, f'одно INFO на исполнение (fuse={fuse})')

    @staticmethod
    def _infos(kernel):
        return [n for n in kernel.notifications.ring_snapshot()
                if n.code == 'multimodal.preferred_execution_ignored' and n.severity == SEVERITY_INFO]


class FusionTest(MultimodalAsyncCase):
    def pooled(self, kernel, name, session, **kwargs):
        return self.register(kernel, Processor(name=name, session=session, types=TEXT, execution=EXECUTION_POOL_ONLY,
                                               **kwargs, max_duration=9.05))

    def acquisitions(self, kernel):
        seen = []

        def handler(payload):
            seen.append(payload.worker)

        with as_module('observer'):
            kernel.events.kernel_subscribe_atomic(WORKER_ACQUIRED, handler, FORM_SYNC)
        return seen

    async def test_parameter_addresses_checked_before_acquisition(self):
        kernel = self.make_kernel()
        self.pooled(kernel, 'processor_text_upper', samples.Upper, parameters=(Field('suffix', 'str', default=''),))
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_text_upper',))
        seen = self.acquisitions(kernel)
        for wrong in ({'processor_text_upre': {}}, {'quality': 20}, []):
            for fuse in (True, False):
                with self.assertRaisesRegex(EffectorChainError, 'processor_text_upper'):
                    await chain.run_async(self.text('seed'), wrong, fuse=fuse)
        self.assertEqual(seen, [])

    async def check_intermediate(self, outputs, culprit):
        kernel = self.make_kernel()
        params = (Field('suffix', 'str', default=''),)
        self.register(kernel, Converter(name='converter_audit_first', session=samples.Upper,
                                       pairs=[('text/plain', target) for target in outputs], parameters=params,
                                       execution=EXECUTION_POOL_ONLY, max_duration=5))
        self.register(kernel, Converter(name='converter_audit_second', session=samples.UnexpectedItem,
                                       pairs=[('text/intermediate', 'text/plain')], parameters=params,
                                       execution=EXECUTION_POOL_ONLY, max_duration=5))
        chain = kernel.multimodal.kernel_build_chain_atomic(('converter_audit_first', 'converter_audit_second'))
        for fuse in (False, True):
            with self.assertRaisesRegex(EffectorExecutionError, culprit) as caught:
                await chain.run_async(self.text('seed'), fuse=fuse)
            self.assertIn('тип', str(caught.exception))
            self.assertNotIn('AssertionError', str(caught.exception))
            self.assertIn(culprit, ' '.join(caught.exception.__notes__))
            self.assertFalse(any(entry.code == 'errors.reported' for entry in kernel.notifications.ring_snapshot()))

    async def test_intermediate_output_outside_passport(self):
        await self.check_intermediate(('text/intermediate',), 'converter_audit_first')

    async def test_intermediate_input_outside_passport(self):
        await self.check_intermediate(('text/intermediate', 'text/plain'), 'converter_audit_second')

    async def test_analyzer_output_checked_and_generator_receives_coerced_structure(self):
        kernel = self.make_kernel()
        for name, session in (('analyzer_text_describe', samples.Describe), ('analyzer_text_liar', samples.Liar)):
            self.register(kernel, Analyzer(name=name, session=session, input_types=TEXT, execution=EXECUTION_POOL_ONLY,
                                           output_schema=Schema((Field('width', 'int'),)), max_duration=5))
        self.register(kernel, Generator(name='generator_text_painter', session=samples.Painter, output_types=TEXT,
                                        input_schema=Schema((Field('title', 'str', 'untitled'), Field('width', 'float', Decimal('1.5')))),
                                        execution=EXECUTION_POOL_ONLY, max_duration=5))
        for fuse in (False, True):
            good = kernel.multimodal.kernel_build_chain_atomic(('analyzer_text_describe', 'generator_text_painter'))
            self.assertEqual((await good.run_async(self.text('seed'), fuse=fuse)).text, 'seed:4.0')
            bad = kernel.multimodal.kernel_build_chain_atomic(('analyzer_text_liar', 'generator_text_painter'))
            with self.assertRaisesRegex(EffectorExecutionError, 'analyzer_text_liar'):
                await bad.run_async(self.text('seed'), fuse=fuse)

    async def test_finish_checked_after_valid_feed(self):
        kernel = self.make_kernel()
        self.pooled(kernel, 'processor_text_tail', samples.BrokenTail, input_stream=True, output_stream=True)
        self.pooled(kernel, 'processor_text_identity', samples.Identity)
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_text_tail', 'processor_text_identity'))
        for fuse in (True, False):
            async with contextlib.aclosing(chain.iterate_async(self.text('first'), fuse=fuse)) as stream:
                self.assertEqual((await anext(stream)).text, 'first')
                with self.assertRaisesRegex(EffectorExecutionError, 'processor_text_tail'):
                    await anext(stream)

    async def test_fused_and_unfused_give_the_same_result(self):
        kernel = self.make_kernel()
        self.pooled(kernel, 'processor_text_frames', samples.Frames, output_stream=True,
                    parameters=(Field('start', 'int', default=0),))
        self.pooled(kernel, 'processor_text_pid', samples.PidText)
        self.pooled(kernel, 'processor_text_upper', samples.Upper, parameters=(Field('suffix', 'str', default=''),))
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_text_frames', 'processor_text_pid',
                                                             'processor_text_upper'))
        seen = self.acquisitions(kernel)
        fused = [c.text async for c in chain.iterate_async(self.text('3'))]
        fused_acquisitions = len(seen)
        pids = {text.rsplit('@', 1)[1] for text in fused}
        self.assertEqual(len(pids), 1, 'объединённый сегмент — один воркер')
        self.assertNotEqual(pids.pop(), str(world.getpid()))
        self.assertEqual(fused_acquisitions, 1, 'сегмент — одна аренда')
        unfused = [c.text async for c in chain.iterate_async(self.text('3'), fuse=False)]
        self.assertEqual([t.rsplit('@', 1)[0] for t in fused], [t.rsplit('@', 1)[0] for t in unfused])
        self.assertEqual(len(seen) - fused_acquisitions, 1,
                         'без объединения — те же звенья отдельными сеансами, но аренда на цепочку одна')

    async def test_a_link_without_a_result_is_the_same_error_fused_and_unfused(self):
        """ТЗ 1.15ж, пакет 1.11 (MM-03): «элемент → элемент» после потока — к каждому элементу (`Select`, арх 043
        §5а): сеанс без результата — ошибка с именем звена, а не молча пропущенный элемент; объединённый сегмент и
        звенья порознь дают одну и ту же ошибку."""
        kernel = self.make_kernel()
        self.pooled(kernel, 'processor_text_frames', samples.Frames, output_stream=True,
                    parameters=(Field('start', 'int', default=0),))
        self.pooled(kernel, 'processor_text_silent', samples.Silent)
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_text_frames', 'processor_text_silent'))
        errors = []
        for fuse in (True, False):
            with self.assertRaises(EffectorExecutionError) as caught:
                async with contextlib.aclosing(chain.iterate_async(self.text('2'), fuse=fuse)) as items:
                    async for _item in items:
                        self.fail(f'fuse={fuse}: звено без результата отдало элемент')
            errors.append(caught.exception)
        for fuse, error in zip((True, False), errors):
            self.assertIn('ни одного результата', str(error), f'fuse={fuse}')
            self.assertIn('processor_text_silent', str(error) + ' '.join(getattr(error, '__notes__', ())),
                          f'fuse={fuse}: ошибка называет звено')

    async def test_stream_input_link_fuses_with_its_neighbours(self):
        kernel = self.make_kernel()
        self.pooled(kernel, 'processor_text_frames', samples.Frames, output_stream=True,
                    parameters=(Field('start', 'int', default=0),))
        self.pooled(kernel, 'processor_text_pid', samples.PidText)
        self.pooled(kernel, 'processor_text_join', samples.Concat, input_stream=True)
        self.pooled(kernel, 'processor_text_stamp', samples.PidText)
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_text_frames', 'processor_text_pid',
                                                             'processor_text_join', 'processor_text_stamp'))
        self.assertFalse(chain.output_stream, 'накопитель над потоком — один результат')
        seen = self.acquisitions(kernel)
        fused = (await within(chain.run_async(self.text('3')))).text
        self.assertEqual(len(seen), 1, 'звено, принимающее поток, объединяется с соседями — одна аренда')
        pids = set(re.findall(r'@(\d+)', fused))
        self.assertEqual(len(pids), 1, 'все звенья — в одном воркере')
        self.assertNotEqual(pids.pop(), str(world.getpid()))
        unfused = (await within(chain.run_async(self.text('3'), fuse=False))).text
        self.assertEqual(re.sub(r'@\d+', '', fused), re.sub(r'@\d+', '', unfused))
        self.assertEqual(re.sub(r'@\d+', '', fused), 'кадр 0кадр 1кадр 2')

    async def test_segment_fed_by_a_stream_sees_the_whole_stream(self):
        kernel = self.make_kernel()
        self.register(kernel, Processor(name='processor_text_frames', session=samples.Frames, types=TEXT,
                                        output_stream=True, parameters=(Field('start', 'int', default=0),),
                                        max_duration=9.05))
        self.pooled(kernel, 'processor_text_join', samples.Concat, input_stream=True)
        self.pooled(kernel, 'processor_text_stamp', samples.PidText)
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_text_frames', 'processor_text_join',
                                                             'processor_text_stamp'))
        seen = self.acquisitions(kernel)
        result = (await within(chain.run_async(self.text('3')))).text
        self.assertEqual(result.rsplit('@', 1)[0], 'кадр 0кадр 1кадр 2',
                         'накопитель в сегменте получает весь входной поток, а не по элементу')
        self.assertEqual(len(seen), 1)

    async def test_fused_segment_is_lazy(self):
        kernel = self.make_kernel()
        self.pooled(kernel, 'processor_text_endless', samples.EndlessWithWitness, output_stream=True)
        self.pooled(kernel, 'processor_text_pid', samples.PidText)
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_text_endless', 'processor_text_pid'))
        with world.TemporaryDirectory() as folder:
            iterator = chain.iterate_async(self.text(os.path.join(folder, 'w')))
            self.assertEqual((await within(iterator.__anext__())).text.rsplit('@', 1)[0], 'первый',
                             'объединённый сегмент тянет следующий результат по запросу')
            await iterator.aclose()

    async def test_chain_never_holds_two_leases_runs_on_one_worker(self):
        """Цепочка берёт одну аренду на всё исполнение: открытые сеансы потоковых звеньев не держат по воркеру
        каждый, и цепочка не ждёт сама себя при любом потолке воркеров (захват с ожиданием — дедлок)."""
        kernel = self.make_kernel(multimodal_pool_max_workers=1)
        self.pooled(kernel, 'processor_text_frames', samples.Frames, output_stream=True,
                    parameters=(Field('start', 'int', default=0),))
        self.pooled(kernel, 'processor_text_pid', samples.PidText)
        self.register(kernel, self.processor())                       # звено в процессе между пуловыми
        self.pooled(kernel, 'processor_text_join', samples.Concat, input_stream=True)
        self.pooled(kernel, 'processor_text_stamp', samples.PidText)
        chain = kernel.multimodal.kernel_build_chain_atomic(('processor_text_frames', 'processor_text_pid',
                                                             'processor_text_upper', 'processor_text_join',
                                                             'processor_text_stamp'))
        seen = self.acquisitions(kernel)
        fused = (await within(chain.run_async(self.text('3')))).text
        unfused = (await within(chain.run_async(self.text('3'), fuse=False))).text
        self.assertEqual(len(seen), 2, 'по одной аренде на исполнение цепочки')
        self.assertEqual(re.sub(r'@\d+', '', fused), re.sub(r'@\d+', '', unfused))
        self.assertEqual(re.sub(r'@\d+', '', fused), 'КАДР 0КАДР 1КАДР 2')
