# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Сторона без ядра в процессе-воркере читает тело по ссылке на файл синхронно (вердикт архитектора, заход 1.11г):
в отдельном процессе нет ни замка ядра, ни цикла, который чтение файла могло бы задушить, поэтому синхронная попытка
у чанка стороны без ядра там всегда удаётся. Процесс отмечает себя воркером (`is_worker_process`); внутрипроцессный
режим пула воркером не является — там правила ядра, попытка на файле отвечает «нет»."""

from kernel.serialization.structural import BODY_FILE_REF, RECIPIENT_PROCESS_WITHOUT_KERNEL, PackModes
from kernel.workers import MODE_IN_PROCESS, is_worker_process
from tests._support import world
from tests.contract.kernel.worker_pool import samples
from tests.contract.kernel.worker_pool._support import WorkerAsyncCase, within


def _modes():
    return PackModes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL, own_file_body=BODY_FILE_REF,
                     foreign_file_body=BODY_FILE_REF, file_ref_threshold=0)


class WorkerSyncReadsTest(WorkerAsyncCase):
    async def test_worker_process_reads_a_file_body_synchronously(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel, pack_modes=_modes())
        chunk = await self.cold_chunk(kernel, seed=31)
        report = await within(worker.run_async(samples.probe_reads, (chunk,)))
        self.assertTrue(report['in_worker'], 'процесс-воркер знает, что он воркер')
        self.assertEqual(report['placement'], 'own_file', 'тело приехало ссылкой на файл')
        self.assertEqual(report['sync_read'], bytes(await chunk.read_async(0, 16)), 'попытка синхронно удалась')
        self.assertEqual(report['pid'] != world.getpid(), True)
        self.assertFalse(is_worker_process(), 'процесс системы воркером не является')

    async def test_in_process_worker_keeps_the_kernel_rules(self):
        kernel = self.make_worker_kernel()
        worker = self.worker(kernel, mode=MODE_IN_PROCESS, pack_modes=_modes())
        chunk = await self.cold_chunk(kernel, seed=32)
        report = await within(worker.run_async(samples.probe_reads, (chunk,)))
        self.assertFalse(report['in_worker'])
        self.assertEqual(report['placement'], 'own_file')
        self.assertIsNone(report['sync_read'], 'в процессе системы файл синхронно не читается — как у холодного')
        self.assertEqual(report['async_read'], bytes(await chunk.read_async(0, 16)))
