# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11г §1 п.26: удаление эффектора во время работы — атомарное отказывает «занят», асинхронное сразу запрещает
новые запуски, дожидается работающих (открытый сеанс, задача в пуле) и снимает; удаление себя изнутри — отказ;
порядок «вход против удаления» без проскока (чередование корутин; детерминированная гонка — ячейка с подножкой)."""
import asyncio

from kernel.multimodal import (EXECUTION_POOL_ONLY, EffectorExecutionError, EffectorInUseError,
                               EffectorRegistrationError, Field, Processor)
from sync.busy_cell import BusyCell
from tests._support import worker_gates
from tests._support.waiting import wait_until_async
from tests.contract.kernel.multimodal_manager import samples
from tests.contract.kernel.multimodal_manager._support import MultimodalAsyncCase, as_module, within


class EffectorDeleteTest(MultimodalAsyncCase):
    async def test_atomic_delete_refuses_while_session_is_open(self):
        kernel = self.make_kernel()
        frames = self.register(kernel, Processor(name='processor_text_frames', session=samples.Frames,
                                                 types=('text/plain',), output_stream=True, max_duration=9.05))
        with frames.session(self.text('3')):
            with as_module('demo'):
                with self.assertRaises(EffectorInUseError):
                    kernel.multimodal.kernel_delete_effector_atomic('processor_text_frames')
        with as_module('demo'):
            kernel.multimodal.kernel_delete_effector_atomic('processor_text_frames')

    async def test_async_delete_forbids_new_runs_and_waits_for_the_running(self):
        """Работающий держится на воротах теста: «ждёт работающего» не зависит от того, сколько времени прошло между
        запуском и удалением. Запрет новых запусков ждём предикатом (ячейка закрыта), не сном."""
        kernel = self.make_kernel()
        slow = self.register(kernel, self.gated_analyzer())
        raw = self.hot_chunk(kernel, b'x', type_hint='test/raw')
        folder = self.tmp_dir()
        running = asyncio.ensure_future(slow.invoke_async(raw, self.gate(folder, 'run')))
        self.assertTrue(await worker_gates.wait_entered_async(folder, 'run'), 'работа идёт в воркере')
        with as_module('demo'):
            deleting = asyncio.ensure_future(kernel.multimodal.kernel_delete_effector_async('analyzer_test_gated'))
        self.assertTrue(await wait_until_async(lambda: slow._state.closed), 'удаление закрыло ячейку занятости')
        with self.assertRaises(EffectorExecutionError):
            await within(slow.invoke_async(raw, self.gate(folder, 'late')))     # новые запуски запрещены сразу
        self.assertFalse(worker_gates.is_marked(folder, 'late.in'), 'отвергнутый запуск в воркер не дошёл')
        self.assertFalse(deleting.done(), 'ждёт работающего: ворота закрыты, работа не кончилась')
        worker_gates.open_gate(folder, 'run')
        await within(running)
        await within(deleting)
        self.assertFalse(kernel.multimodal.kernel_effector_exists_atomic('analyzer_test_gated'))

    async def test_deleting_itself_from_inside_is_refused(self):
        kernel = self.make_kernel()
        frames = self.register(kernel, Processor(name='processor_text_frames', session=samples.Frames,
                                                 types=('text/plain',), output_stream=True, max_duration=9.05))
        with frames.session(self.text('3')):
            with as_module('demo'):
                from kernel.action_context import ActionFrame, FRAME_EFFECTOR, frame_scope
                with frame_scope(ActionFrame(kind=FRAME_EFFECTOR, module='demo', entity='processor_text_frames')):
                    with self.assertRaises(EffectorRegistrationError):
                        await within(kernel.multimodal.kernel_delete_effector_async('processor_text_frames'))

    async def test_no_run_slips_through_after_the_deletion_in_a_coroutine_interleaving(self):
        """Корутины одного цикла чередуются на `await`: запуски идут, пока удаление не отвергнет первый; удаление
        стартует, когда хоть один запуск прошёл. После отказа ни один вход не проскочил — исход не зависит от скорости
        цикла. Это проверка «после удаления ни одного входа», а не гонка потоков; детерминированная гонка «вход против
        удаления» — `BusyCellProtocolTest` (ячейка с подножкой)."""
        kernel = self.make_kernel()
        upper = self.register(kernel, self.processor())
        outcomes = []

        async def run_many():
            while 'refused' not in outcomes:
                try:
                    await upper.invoke_async(self.text('a'))
                    outcomes.append('ok')
                except EffectorExecutionError:
                    outcomes.append('refused')
                await asyncio.sleep(0)

        runner = asyncio.ensure_future(run_many())
        self.assertTrue(await wait_until_async(lambda: 'ok' in outcomes), 'запуски идут')
        with as_module('demo'):
            await within(kernel.multimodal.kernel_delete_effector_async('processor_text_upper'))
        await within(runner)
        self.assertIn('refused', outcomes)
        cut = outcomes.index('refused')
        self.assertNotIn('ok', outcomes[cut:], 'после удаления ни один запуск не проскочил')


class _CellWithTrip(BusyCell):
    """Ячейка занятости с подножкой: перед первым входом срабатывает чужое действие (удаление под замком ядра) —
    детерминированная версия гонки «вход против удаления» (MM-01)."""

    __slots__ = ('_trip',)

    def __init__(self, trip):
        super().__init__()
        self._trip = trip

    def try_enter(self):
        trip, self._trip = self._trip, None
        if trip is not None:
            trip()
        return super().try_enter()


class BusyCellProtocolTest(MultimodalAsyncCase):
    """ТЗ 1.15ж, пакет 2.1 (MM-01, MM-05а, MM-05б): все снимающие закрывают ячейку занятости до снятия; закрытая
    выгрузкой не открывается отменой чужого удаления; удаление с ожиданием закрытого присоединяется к ожиданию."""

    async def _slow_running(self, kernel, name='analyzer_test_gated'):
        """Работающий анализатор на воротах теста: внутри воркера, ячейка занятости считает один вход."""
        slow = self.register(kernel, self.gated_analyzer(name))
        raw = self.hot_chunk(kernel, b'x', type_hint='test/raw')
        folder = self.tmp_dir()
        running = asyncio.ensure_future(slow.invoke_async(raw, self.gate(folder, 'run')))
        self.assertTrue(await worker_gates.wait_entered_async(folder, 'run'), 'работа идёт в воркере')
        self.assertEqual(kernel.multimodal._running(slow), 1)
        return slow, raw, running, folder

    async def _delete_started(self, kernel, slow, name='analyzer_test_gated'):
        """Асинхронное удаление поставлено и дошло до ожидания работающих: оно присоединилось к ячейке (счётчик
        присоединившихся вырос), дальше только ждёт."""
        before = slow._deleters
        with as_module('demo'):
            deleting = asyncio.ensure_future(kernel.multimodal.kernel_delete_effector_async(name))
        self.assertTrue(await wait_until_async(lambda: slow._deleters > before), 'удаление присоединилось к ожиданию')
        return deleting

    async def test_atomic_delete_between_the_check_and_the_entry_refuses_the_entry(self):
        kernel = self.make_kernel()
        upper = self.register(kernel, self.processor())
        ran = []
        original_session = upper.sync_session_class

        def delete_under_lock():
            with as_module('demo'):
                kernel.multimodal.kernel_delete_effector_atomic('processor_text_upper')
        upper._state = _CellWithTrip(delete_under_lock)
        with self.assertRaises(EffectorExecutionError):
            await upper.invoke_async(self.text('a'))
        self.assertFalse(kernel.multimodal.kernel_effector_exists_atomic('processor_text_upper'))
        self.assertEqual(upper._state.entries, 0, 'вход в снятый эффектор не состоялся')
        self.assertIsNotNone(original_session)
        self.assertEqual(ran, [])

    async def test_cancel_of_a_deletion_does_not_reopen_an_effector_retired_by_unload(self):
        kernel = self.make_kernel()
        slow, raw, running, folder = await self._slow_running(kernel)
        deleting = await self._delete_started(kernel, slow)
        retired = asyncio.ensure_future(kernel.multimodal.kernel_retire_effectors_of_async('demo'))
        self.assertTrue(await wait_until_async(lambda: slow._state.retired), 'выгрузка закрыла ячейку')
        deleting.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await deleting
        with self.assertRaises(EffectorExecutionError):
            await within(slow.invoke_async(raw, self.gate(folder, 'late')))      # выгрузка закрыла — отмена не открыла
        worker_gates.open_gate(folder, 'run')
        await within(running)
        self.assertTrue(await within(retired))
        with as_module('demo'):
            kernel.multimodal.kernel_delete_effector_atomic('analyzer_test_gated')   # закрыт и пуст — без ошибки
        self.assertFalse(kernel.multimodal.kernel_effector_exists_atomic('analyzer_test_gated'))

    async def test_async_delete_of_a_retired_effector_joins_the_wait(self):
        kernel = self.make_kernel()
        slow, raw, running, folder = await self._slow_running(kernel)
        retired = asyncio.ensure_future(kernel.multimodal.kernel_retire_effectors_of_async('demo'))
        self.assertTrue(await wait_until_async(lambda: slow._state.retired), 'выгрузка закрыла ячейку')
        deleting = await self._delete_started(kernel, slow)
        self.assertFalse(deleting.done(), 'присоединилось к ожиданию работающего, а не отказало «уже удаляется»')
        worker_gates.open_gate(folder, 'run')
        await within(running)
        await within(deleting)
        self.assertTrue(await within(retired))
        self.assertFalse(kernel.multimodal.kernel_effector_exists_atomic('analyzer_test_gated'))

    async def test_second_async_delete_joins_and_survives_the_cancel_of_the_first(self):
        kernel = self.make_kernel()
        slow, raw, running, folder = await self._slow_running(kernel)
        first = await self._delete_started(kernel, slow)
        second = await self._delete_started(kernel, slow)
        first.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        with self.assertRaises(EffectorExecutionError):
            await within(slow.invoke_async(raw, self.gate(folder, 'late')))      # второе удаление держит ячейку закрытой
        worker_gates.open_gate(folder, 'run')
        await within(running)
        await within(second)
        self.assertFalse(kernel.multimodal.kernel_effector_exists_atomic('analyzer_test_gated'))


class AsyncDeleteVetoTest(MultimodalAsyncCase):
    """ТЗ 1.15ж, пакет 2.3 (MM-06): вето синхронного обработчика на «перед асинхронным удалением» отменяет удаление —
    ошибка вызвавшему, эффектор в строю, вход разрешён."""

    async def test_veto_keeps_the_effector(self):
        from kernel.events import HandlerResult
        kernel = self.make_kernel()
        upper = self.register(kernel, self.processor())
        self.subscribe(kernel, 'before_kernel_delete_effector_async', lambda payload: HandlerResult.veto('нельзя 0905'))
        with as_module('demo'), self.assertRaises(EffectorRegistrationError) as caught:
            await within(kernel.multimodal.kernel_delete_effector_async('processor_text_upper'))
        self.assertIn('нельзя 0905', str(caught.exception))
        self.assertTrue(kernel.multimodal.kernel_effector_exists_atomic('processor_text_upper'))
        await within(upper.invoke_async(self.text('a')))
