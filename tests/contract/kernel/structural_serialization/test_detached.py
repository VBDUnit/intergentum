# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11а §3.8: получатель без ядра. В дочернем процессе без `Kernel` из записей собирается чанк с теми же
четырьмя методами чтения; тело из байт и тело по ссылке читаются байт-в-байт; подмена файла между проверками —
ошибка с именем чанка; мета едет и возвращается нетронутой; флаг «ошибочный» у чанка родителя взводит родитель
обычным чтением через чанк, не ребёнок."""
import asyncio
import multiprocessing

from kernel.entities.meta import AREA_SEMILOCAL
from kernel.serialization import kernel_deserialize_non_atomic, kernel_serialize_non_atomic
from kernel.serialization.structural import (BODY_FILE_REF, RECIPIENT_PROCESS_WITHOUT_KERNEL, DetachedUnpackContext,
                                             PackContext)
from tests.contract.kernel.structural_serialization._support import (COLD_SIZE, LINK_SIZE, StructuralAsyncContractCase,
                                                                     as_module, modes, payload)
from tests.contract.sync._support import DEADLINE

CHILD_DEADLINE = DEADLINE * 4


def _child_reads(block, conn):
    """Сторона без ядра: ядра нет; записи → чанки; чтение всеми методами; по сигналу родителя — повторное чтение."""
    from kernel.kernel import Kernel
    from kernel.entities.chunks import DetachedBinaryChunk, TextChunk
    from kernel.serialization.structural import DetachedBodyChangedError
    report = {'kernel_alive': Kernel._alive_kernel is not None}
    values, _ = kernel_deserialize_non_atomic(block)
    context = DetachedUnpackContext()
    chunks = []
    for value in values:
        chunk = context.unpack_non_atomic(value)
        chunks.append(chunk)
    report['types'] = [type(chunk).__name__ for chunk in chunks]
    report['is_detached'] = [isinstance(chunk, DetachedBinaryChunk) for chunk in chunks if not isinstance(chunk, TextChunk)]
    report['sync_reads'] = [None if chunk.try_read_atomic(0, 8) is None else bytes(chunk.try_read_atomic(0, 8))
                            for chunk in chunks if not isinstance(chunk, TextChunk)]

    async def read_all():
        out = []
        for chunk in chunks:
            if isinstance(chunk, TextChunk):
                out.append(chunk.text.encode('utf-8'))
            else:
                out.append(bytes(await chunk.read_all_async()))
                out.append(bytes(await chunk.read_async(10, 5)))
        return out
    report['bodies'] = asyncio.run(read_all())
    report['temperatures'] = [chunk.temperature for chunk in chunks if not isinstance(chunk, TextChunk)]
    report['corrupted'] = [chunk.is_corrupted for chunk in chunks if not isinstance(chunk, TextChunk)]
    report['meta'] = [sorted((key.area, key.name, key.owner, value) for key, value in chunk.meta.all_pairs_raw())
                      for chunk in chunks]
    repacked = PackContext(modes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL))
    report['repacked_meta'] = [repacked.pack_meta_non_atomic(chunk.meta) for chunk in chunks]
    conn.send(report)
    conn.recv()                                   # родитель подменил файлы
    outcome = []
    for chunk in chunks:
        if isinstance(chunk, TextChunk):
            continue
        try:
            asyncio.run(chunk.read_all_async())
            outcome.append('ok')
        except DetachedBodyChangedError as error:
            outcome.append(f'{type(error).__name__}:{chunk.visible_name in str(error)}')
    conn.send(outcome)
    conn.close()


class DetachedReceiverTest(StructuralAsyncContractCase):
    async def test_child_without_kernel_reads_bytes_and_files_and_reports_changes(self):
        kernel = self.make_kernel_for_structures()
        hot = self.hot_chunk(kernel, payload(300, 30), type_hint='image/png')
        cold = await self.cold_chunk(kernel, seed=31)
        path = self.link_file(seed=32)
        link = await self.link_chunk(kernel, path)
        with as_module('mod_x'):
            hot.meta.set(AREA_SEMILOCAL, 'mod_x.tag', 'v')
            link.meta.set(AREA_SEMILOCAL, 'mod_x.tag', 'w')
        from kernel.entities.chunks import TextChunk
        text = TextChunk('текст')
        context = PackContext(modes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL, own_file_body=BODY_FILE_REF,
                                    foreign_file_body=BODY_FILE_REF, dedup_bodies=False), kernel=kernel)
        records = tuple(context.pack_chunk_non_atomic(chunk) for chunk in (text, hot, cold, link))
        result = context.finish_non_atomic()
        self.assertEqual(len(result.holds), 2, 'по скоупу на каждую выданную ссылку: своп и чужой файл')
        block = kernel_serialize_non_atomic(records)
        spawn = multiprocessing.get_context('spawn')
        parent_conn, child_conn = spawn.Pipe()
        child = spawn.Process(target=_child_reads, args=(block, child_conn), daemon=True)
        child.start()
        try:
            self.assertTrue(parent_conn.poll(CHILD_DEADLINE), 'ребёнок не отчитался вовремя')
            report = parent_conn.recv()
            self.assertFalse(report['kernel_alive'], 'в воркере ядра нет')
            self.assertEqual(report['types'], ['TextChunk', 'DetachedBinaryChunk', 'DetachedBinaryChunk', 'DetachedBinaryChunk'])
            self.assertEqual(report['is_detached'], [True, True, True])
            self.assertEqual(report['sync_reads'][0], payload(300, 30)[:8], 'тело из байт читается синхронно')
            self.assertIsNone(report['sync_reads'][1], 'тело в файле синхронно не читается — как у холодного')
            self.assertIsNone(report['sync_reads'][2])
            self.assertEqual(report['bodies'], ['текст'.encode('utf-8'),
                                                payload(300, 30), payload(300, 30)[10:15],
                                                payload(COLD_SIZE, 31), payload(COLD_SIZE, 31)[10:15],
                                                payload(LINK_SIZE, 32), payload(LINK_SIZE, 32)[10:15]])
            self.assertEqual(report['temperatures'], ['hot', 'cold', 'cold'])
            self.assertEqual(report['corrupted'], [False, False, False], 'флаг стороне без ядра не принадлежит')
            self.assertEqual(report['meta'][1], [(AREA_SEMILOCAL, 'mod_x.tag', 'mod_x', 'v')])
            self.assertEqual(report['meta'][3], [(AREA_SEMILOCAL, 'mod_x.tag', 'mod_x', 'w')])
            own_meta = [PackContext(modes()).pack_meta_non_atomic(chunk.meta) for chunk in (text, hot, cold, link)]
            self.assertEqual(report['repacked_meta'], own_meta, 'мета вернулась нетронутой')
            # Подмена обоих файлов между чтениями ребёнка.
            cold_path = cold.body_location_atomic().path
            self.tamper(cold_path)
            self.tamper(path)
            parent_conn.send('tampered')
            self.assertTrue(parent_conn.poll(CHILD_DEADLINE))
            outcome = parent_conn.recv()
            self.assertEqual(outcome, ['ok', 'DetachedBodyChangedError:True', 'DetachedBodyChangedError:True'])
        finally:
            child.join(CHILD_DEADLINE)
            if child.is_alive():
                child.kill()
            for hold in result.holds:
                hold.release()
        # Родитель взводит флаг сам — обычным чтением через чанк, задевающим файл (реакция `warn`: байты отданы с
        # предупреждением, флаг взведён; при `raise` было бы исключение).
        self.assertFalse(cold.is_corrupted)
        await cold.read_all_async()
        self.assertTrue(cold.is_corrupted)
        self.assertFalse(link.is_corrupted)
        await link.read_all_async()
        self.assertTrue(link.is_corrupted)
        self.assert_no_warnings(kernel, allowed=('blocks.corrupted', 'blocks.read_of_corrupted', 'blocks.file_changed'))


class KernellessIdentityTest(StructuralAsyncContractCase):
    """Сторона без ядра не рождает ленивый идентификатор (случайность — только актом ядра): чанк, созданный там и
    ещё без идентификатора, едет без него — получатель родит свой (найдено пулом воркеров, заход 1.11г)."""

    async def test_fresh_chunks_travel_without_identifier(self):
        from kernel.entities.chunks import DetachedBinaryChunk, TextChunk
        from kernel.serialization.structural import RECIPIENT_PROCESS_WITH_KERNEL
        text = TextChunk('создан в воркере')
        binary = DetachedBinaryChunk(b'bytes', type_hint='test/raw')
        context = PackContext(modes(recipient=RECIPIENT_PROCESS_WITH_KERNEL))
        for chunk in (text, binary):
            record = context.pack_value_non_atomic(chunk)
            self.assertIsNone(record.fields[1], 'идентификатора нет — запись без него')
            self.assertFalse(chunk.identifier_generated, 'сторона без ядра идентификатор не родила')
        named = TextChunk('с идентификатором')
        kernel = self.make_kernel_for_structures()
        identifier = str(named.id)
        self.assertEqual(PackContext(modes(recipient=RECIPIENT_PROCESS_WITH_KERNEL)).pack_value_non_atomic(named)
                         .fields[1], identifier, 'уже рождённый идентификатор едет как есть')
        self.assertIsNotNone(kernel)
