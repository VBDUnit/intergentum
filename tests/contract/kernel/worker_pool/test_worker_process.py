# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11в §2.5, §4 п.3–4: воркер в отдельном процессе — результат, ленивый импорт, исходы и хост-постметод,
таймаут без повтора, смерть, одна задача за раз, задачи из чужого контекста, три режима остановки."""
import asyncio
import os
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from kernel.acts.builtin import proc
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.serialization.structural import BODY_FILE_REF, RECIPIENT_PROCESS_WITHOUT_KERNEL, PackModes
from kernel.workers import (OUTCOME_DIED, OUTCOME_FAILED, OUTCOME_OK, OUTCOME_TIMEOUT, STOP_EMERGENCY, STOP_GRACEFUL,
                            STOP_HYBRID, RemoteTaskError, RemoteTaskTimeoutError, RemoteWorkerBusyError,
                            RemoteWorkerDiedError, RemoteWorkerStoppedError)
from tests._support import world, worker_gates
from tests.contract.kernel.worker_pool import lazy_target, samples
from tests.contract.kernel.worker_pool._support import LAZY_TARGET, WorkerAsyncCase, as_module, within
from tests.contract.kernel.transport_075._support import payload
from tests.contract.sync._support import QUANTUM, deadline_sanity


class ProcessWorkerTest(WorkerAsyncCase):
    @staticmethod
    async def _warm_up(worker):
        """Первая задача воркера платит за запуск процесса и импорт модуля образцов; таймаут задачи отсчитывается от
        отправки, поэтому тесты «убит по таймауту» сначала прогревают воркер, а не ставят таймаут на импорт."""
        await within(worker.run_async(samples.add, (1, 1)))

    async def test_result_lives_in_another_process_and_import_is_lazy(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        self.assertEqual(await within(worker.run_async(samples.add, (2, 3))), 5)
        pid = await within(worker.run_async(samples.report_pid))
        self.assertNotEqual(pid, world.getpid())
        self.assertFalse(await within(worker.run_async(samples.is_imported, (LAZY_TARGET,))),
                         'модуль задачи не импортирован до первой задачи из него')
        self.assertEqual(await within(worker.run_async(lazy_target.import_count)), 1)
        self.assertEqual(await within(worker.run_async(lazy_target.import_count)), 1, 'импорт один раз')
        self.assertEqual(await within(worker.run_async(samples.report_pid)), pid, 'тот же процесс')

    async def test_void_async_kwargs_and_chunks(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        self.assertIsNone(await within(worker.run_async(samples.returns_nothing)))
        self.assertEqual(await within(worker.run_async(samples.async_mul, (6, 7))), 42)
        self.assertEqual(await within(worker.run_async(samples.add, kwargs={'a': 1, 'b': 2})), 3)
        with as_module('owner'):
            body = payload(5000, 3)
            chunk = self.hot_chunk(kernel, body, type_hint='image/png', extension='png')
        back = await within(worker.run_async(samples.echo, ({'chunk': chunk, 'text': TextChunk('т')},)))
        self.assertIsInstance(back['chunk'], BinaryChunk, 'чанк стороны без ядра стал чанком ядра у родителя')
        self.assertEqual(bytes(back['chunk'].try_read_all()), body)
        self.assertEqual(back['text'].text, 'т')

    async def test_cold_chunk_travels_by_reference_and_hold_is_released(self):
        kernel = self.make_worker_kernel()
        # Порог «тело ссылкой» по умолчанию — настройка ядра (4 МиБ); здесь ноль: любое тело из файла — ссылкой.
        worker = self.worker(kernel, pack_modes=PackModes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL,
                                                          own_file_body=BODY_FILE_REF, foreign_file_body=BODY_FILE_REF,
                                                          file_ref_threshold=0))
        chunk = await self.cold_chunk(kernel, seed=7)
        report = await within(worker.run_async(samples.read_chunk, (chunk,)))
        self.assertTrue(report['by_reference'], 'холодное тело читается воркером по ссылке на файл')
        self.assertEqual(report['size'], chunk.size)
        self.assertEqual(report['head'], bytes(await chunk.read_async(0, 16)))
        self.assertEqual(self.swap_state(kernel).held, 0, 'удержание файла отпущено после исхода задачи')

    async def test_task_exception_keeps_worker_alive_and_post_sees_every_outcome(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        outcomes = []
        pid = await within(worker.run_async(samples.report_pid, post=outcomes.append))
        with self.assertRaises(RemoteTaskError) as caught:
            await within(worker.run_async(samples.raise_value, ('сломалось',), post=outcomes.append))
        self.assertEqual(caught.exception.type_name, 'ValueError')
        self.assertIn('сломалось', caught.exception.text)
        self.assertIn('raise_value', caught.exception.traceback_text)
        self.assertEqual(await within(worker.run_async(samples.report_pid)), pid, 'воркер жив после исключения задачи')
        with self.assertRaises(RemoteWorkerDiedError) as died:
            await within(worker.run_async(samples.exit_with, (3,), post=outcomes.append))
        self.assertEqual(died.exception.exit_code, 3)
        self.assertEqual([o.status for o in outcomes], [OUTCOME_OK, OUTCOME_FAILED, OUTCOME_DIED])
        self.assertTrue(outcomes[1].worker_usable)
        self.assertFalse(outcomes[2].worker_usable)
        with self.assertRaises(RemoteWorkerDiedError):
            await within(worker.run_async(samples.report_pid))
        self.assertEqual((self.notifications(kernel, 'kernel.task_failed') + self.notifications(kernel, 'errors.reported')), (),
                         'ожидаемые задачи воркера не докладываются как упавшие фоновые (ТЗ 1.15ж, пакет 3.2: WP-02)')

    async def test_timeout_kills_and_never_repeats(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        await self._warm_up(worker)
        witness = os.path.join(self.tmp_dir(), 'witness.txt')
        outcomes = []
        with self.assertRaises(RemoteTaskTimeoutError):
            await within(worker.run_async(samples.hang_with_witness, (witness,), timeout=QUANTUM * 50,
                                          post=outcomes.append))
        self.assertEqual([o.status for o in outcomes], [OUTCOME_TIMEOUT])
        self.assertEqual(world.read_text(witness), 'x', 'задача исполнена ровно один раз')

    async def test_last_progress_mark_rides_in_the_death_error(self):
        """Метки хода (заход 1.11г): код задачи отмечается `mark_progress`, пул помнит последнюю метку воркера и
        кладёт её в ошибку смерти; обычный вывод в stderr меткой не считается; между задачами метка сбрасывается;
        перевод строки внутри метки не ломает строку."""
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        self.assertEqual(await within(worker.run_async(samples.mark_then_return, (['раньше'], 7))), 7)
        with self.assertRaises(RemoteWorkerDiedError) as died:
            await within(worker.run_async(samples.mark_then_exit, (['первое', 'второе\nс переводом'], 3)))
        self.assertEqual(died.exception.exit_code, 3)
        self.assertEqual(died.exception.last_mark, 'второе с переводом')
        self.assertIn('второе с переводом', str(died.exception))
        self.assertNotIn('метка хода: «раньше»', str(died.exception), 'метка прошлой задачи не всплывает (в хвосте stderr она есть)')
        worker2 = self.worker(kernel, name='w2')
        self.assertEqual(await within(worker2.run_async(samples.mark_then_return, (['раньше'], 1))), 1)
        with self.assertRaises(RemoteWorkerDiedError) as died:
            await within(worker2.run_async(samples.print_then_exit, (2,)))
        self.assertIsNone(died.exception.last_mark, 'метка сброшена на старте задачи, print — не метка')
        self.assertIn('просто строка в stderr', died.exception.stderr_tail.decode('utf-8'))

    async def test_last_progress_mark_rides_in_the_timeout_error(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        await self._warm_up(worker)
        with self.assertRaises(RemoteTaskTimeoutError) as caught:
            await within(worker.run_async(samples.mark_then_hang, (['шаг 1', 'шаг 2'],), timeout=QUANTUM * 50))
        self.assertEqual(caught.exception.last_mark, 'шаг 2')
        self.assertIn('шаг 2', str(caught.exception))

    @skipUnless(hasattr(os, 'killpg'), 'проверяется отказ ОС при завершении действительной группы POSIX')
    async def test_cleanup_error_preserves_timeout_and_last_mark(self):
        kernel = self.make_worker_kernel(transport_kill_timeout=QUANTUM * 4)
        worker = self.worker(kernel)
        pid = await within(worker.run_async(samples.report_pid))

        def denied(_pid, _signal):
            raise PermissionError('process group denied')

        outcomes = []
        with patch.object(proc, 'os', SimpleNamespace(killpg=denied)):
            with self.assertRaises(RemoteTaskTimeoutError) as caught:
                await within(worker.run_async(samples.mark_then_hang, (['перед уборкой'],), timeout=QUANTUM * 50,
                                              post=outcomes.append))
            self.assertEqual(caught.exception.last_mark, 'перед уборкой')
            self.assertIn('выход воркера не подтверждён', str(caught.exception))
            self.assertTrue(ProcessWorkerStopTest._alive(kernel, pid), 'ошибка ОС не разрешает запасное убийство')
        self.assertEqual([outcome.status for outcome in outcomes], [OUTCOME_TIMEOUT])
        self.assertEqual(len(self.notifications(kernel, 'workers.cleanup_failed')), 1)
        self.assertIsNotNone(await within(worker.stop_async(STOP_EMERGENCY)))
        self.assertFalse(ProcessWorkerStopTest._alive(kernel, pid))

    async def test_one_task_at_a_time(self):
        """Первая задача держится на воротах и отмечает «вошёл»: «воркер занят» проверяется, когда она заведомо внутри,
        а не через пять миллисекунд после старта."""
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        folder = self.tmp_dir()
        first = asyncio.ensure_future(worker.run_async(worker_gates.hold, (folder, 'first', 'первая')))
        self.assertTrue(await worker_gates.wait_entered_async(folder, 'first'), 'первая задача вошла в воркер')
        with self.assertRaises(RemoteWorkerBusyError):
            await worker.run_async(samples.add, (1, 1))
        worker_gates.open_gate(folder, 'first')
        await within(worker.wait_idle_async(deadline_sanity(), QUANTUM))
        self.assertEqual(await first, 'первая')
        await within(worker.wait_idle_async(deadline_sanity(), QUANTUM))   # без задачи — сразу

    async def test_tasks_from_another_identity_use_owner_talons(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        with as_module('stranger'):
            self.assertEqual(await within(worker.run_async(samples.add, (1, 2))), 3)
        with as_module('another'):
            self.assertEqual(await within(worker.run_async(samples.add, (2, 2))), 4)

    async def test_stray_print_does_not_break_the_channel(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        self.assertEqual(await within(worker.run_async(samples.print_and_return, ('цел',))), 'цел')
        self.assertEqual(await within(worker.run_async(samples.add, (1, 1))), 2)


class ProcessWorkerStopTest(WorkerAsyncCase):
    async def test_graceful_stop_exits_with_zero(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        await within(worker.run_async(samples.add, (1, 1)))
        self.assertEqual(await within(worker.stop_async(STOP_GRACEFUL)), 0)
        self.assertEqual(await within(worker.stop_async(STOP_GRACEFUL)), 0, 'повторная остановка — без эффекта')
        with self.assertRaises(RemoteWorkerStoppedError):
            await worker.run_async(samples.add, (1, 1))

    async def test_emergency_stop_kills(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        pid = await within(worker.run_async(samples.report_pid))
        code = await within(worker.stop_async(STOP_EMERGENCY))
        self.assertNotEqual(code, 0)
        self.assertFalse(self._alive(kernel, pid))

    async def test_hybrid_stop_kills_a_hung_worker_after_timeout(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        pid = await within(worker.run_async(samples.report_pid))
        folder = self.tmp_dir()
        hung = asyncio.ensure_future(worker.run_async(worker_gates.hold, (folder, 'hung', 'никогда')))   # ворота не открываются
        self.assertTrue(await worker_gates.wait_entered_async(folder, 'hung'), 'задача внутри воркера и не кончится')
        code = await within(worker.stop_async(STOP_HYBRID, timeout=QUANTUM * 25))
        self.assertNotEqual(code, 0)
        self.assertFalse(self._alive(kernel, pid))
        with self.assertRaises((RemoteWorkerDiedError, RemoteWorkerStoppedError)):
            await within(hung)

    async def test_stop_before_first_task_spawns_nothing(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel)
        self.assertIsNone(await within(worker.stop_async(STOP_GRACEFUL)))

    @patch.object(proc, 'os', SimpleNamespace())
    async def test_forced_shutdown_without_process_group_support(self):
        kernel = self.make_worker_kernel()
        for mode in (STOP_EMERGENCY, STOP_HYBRID):
            with self.subTest(mode=mode):
                worker = self.worker(kernel, name=mode)
                pid = await within(worker.run_async(samples.report_pid))
                folder = self.tmp_dir()
                hung = asyncio.ensure_future(worker.run_async(worker_gates.hold, (folder, mode)))
                self.assertTrue(await worker_gates.wait_entered_async(folder, mode))
                code = await within(worker.stop_async(mode, timeout=QUANTUM * 20))
                self.assertIsNotNone(code)
                self.assertFalse(self._alive(kernel, pid))
                self.assertEqual(await within(worker.stop_async(mode)), code)
                with self.assertRaises((RemoteWorkerDiedError, RemoteWorkerStoppedError)):
                    await within(hung)

    @staticmethod
    def _alive(kernel, pid):
        from kernel.acts import names
        with as_module('owner'):
            return kernel.acts.kernel_get_act_atomic(names.PROCESS_ALIVE_ACT_NAME).run(pid).value

