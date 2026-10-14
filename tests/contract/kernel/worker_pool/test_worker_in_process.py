# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11в §1 п.9, §4 п.5: внутрипроцессный режим — те же результаты и исключения, что у процесса; аргументы и
результат проходят сериализацию туда и обратно (копия); что не уезжает в процесс — не уезжает и здесь."""

from kernel.serialization.structural import UnsupportedValueError
from kernel.workers import (MODE_IN_PROCESS, OUTCOME_FAILED, OUTCOME_OK, STOP_GRACEFUL, RemoteCallableError,
                            RemoteTaskError, RemoteTaskTimeoutError, RemoteWorkerStoppedError)
from tests._support import world
from tests.contract.kernel.worker_pool import samples
from tests.contract.kernel.worker_pool._support import WorkerAsyncCase, within
from tests.contract.sync._support import QUANTUM


class InProcessWorkerTest(WorkerAsyncCase):
    async def test_same_results_in_the_same_process(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel, mode=MODE_IN_PROCESS)
        self.assertEqual(await within(worker.run_async(samples.add, (2, 3))), 5)
        self.assertEqual(await within(worker.run_async(samples.report_pid)), world.getpid())
        self.assertIsNone(await within(worker.run_async(samples.returns_nothing)))
        self.assertEqual(await within(worker.run_async(samples.async_mul, (6, 7))), 42)
        self.assertEqual(await within(worker.run_async(samples.Holder.static_add, (1, 1))), 2)

    async def test_arguments_and_result_are_copies(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel, mode=MODE_IN_PROCESS)
        items = ['своё']
        self.assertEqual(await within(worker.run_async(samples.mutate_and_count, (items,))), 2)
        self.assertEqual(items, ['своё'], 'изменение внутри задачи не видно вызывающему — аргумент копия')
        source = {'k': [1, 2]}
        back = await within(worker.run_async(samples.echo, (source,)))
        self.assertEqual(back, source)
        self.assertIsNot(back, source)

    async def test_exception_and_post(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel, mode=MODE_IN_PROCESS)
        outcomes = []
        with self.assertRaises(RemoteTaskError) as caught:
            await within(worker.run_async(samples.raise_value, ('здесь',), post=outcomes.append))
        self.assertEqual(caught.exception.type_name, 'ValueError')
        self.assertEqual(await within(worker.run_async(samples.add, (1, 1), post=outcomes.append)), 2)
        self.assertEqual([o.status for o in outcomes], [OUTCOME_FAILED, OUTCOME_OK])

    async def test_what_cannot_travel_is_refused_here_too(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel, mode=MODE_IN_PROCESS)
        with self.assertRaises(RemoteCallableError):
            await worker.run_async(lambda: 1)
        with self.assertRaises(UnsupportedValueError):
            await within(worker.run_async(samples.echo, (object(),)))

    async def test_progress_marks_are_kept_in_memory(self):
        """В текущем процессе stderr не слушается: метка хода запоминается в памяти бэкенда и так же попадает
        в ошибку таймаута; синхронное тело (пул потоков слоя) и корутина отмечаются одинаково."""
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel, mode=MODE_IN_PROCESS)
        self.assertEqual(await within(worker.run_async(samples.mark_then_return, (['раньше'], 5))), 5)
        with self.assertRaises(RemoteTaskTimeoutError) as caught:
            await within(worker.run_async(samples.mark_then_hang_async, (['шаг 1', 'шаг 2'],), timeout=QUANTUM * 20))
        self.assertEqual(caught.exception.last_mark, 'шаг 2')
        self.assertIn('шаг 2', str(caught.exception))
        self.assertNotIn('раньше', str(caught.exception))

    async def test_stop(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel, mode=MODE_IN_PROCESS)
        await within(worker.run_async(samples.add, (1, 1)))
        self.assertIsNone(await within(worker.stop_async(STOP_GRACEFUL)))
        with self.assertRaises(RemoteWorkerStoppedError):
            await worker.run_async(samples.add, (1, 1))
