# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11а §3.11: N потоков укладывают пересекающиеся наборы холодных чанков с дедупликацией и удержаниями —
ни одной потерянной записи тела, ни одного неотпущенного удержания, тела не читаются, файлы живы до отпускания."""

from kernel.serialization.structural import (BODY_FILE_REF, LABEL_BINARY_CHUNK_BODY_REF,
                                             RECIPIENT_PROCESS_WITHOUT_KERNEL, DetachedUnpackContext, PackContext)
from sync.threads import spawn_thread
from tests._support import world
from tests.contract.kernel.structural_serialization._support import StructuralAsyncContractCase, modes
from tests.contract.sync._support import DEADLINE, deadline_sanity

THREADS = 16
CHUNKS = 8


class StressTest(StructuralAsyncContractCase):
    async def test_many_threads_pack_overlapping_chunks_by_reference(self):
        kernel = self.make_kernel_for_structures()
        chunks = [await self.cold_chunk(kernel, seed=50 + i) for i in range(CHUNKS)]
        paths = [chunk.body_location_atomic().path for chunk in chunks]
        reads_before = self.swap_state(kernel).cold_reads
        results = [None] * THREADS
        errors = []

        def work(index):
            try:
                mine = chunks[index % CHUNKS:] + chunks[:index % CHUNKS]
                context = PackContext(modes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL, own_file_body=BODY_FILE_REF,
                                            dedup_bodies=True), kernel=kernel)
                records = [context.pack_chunk_non_atomic(chunk) for chunk in mine + mine]
                results[index] = (records, context.finish_non_atomic())
            except BaseException as error:              # поток теста: любая беда — в список, не молча
                errors.append(error)
        threads = [spawn_thread(work, sanity=kernel.is_alive, name=f'pack-{i}', args=(i,)) for i in range(THREADS)]
        for thread in threads:
            # Из корутины — асинхронным этажом: поточный `join` в потоке лупа — нарушение этажа (арх 006 §3).
            await thread.result_async(deadline_sanity(DEADLINE))
        self.assertEqual(errors, [])
        self.assertEqual(self.swap_state(kernel).held, THREADS * CHUNKS, 'каждый контекст держит скоуп на каждый файл')
        for path in paths:
            self.assertTrue(world.exists(path))
        for records, result in results:
            self.assertEqual(len(result.bodies), CHUNKS, 'одно тело на чанк при двух вхождениях')
            self.assertEqual([r.label for r in records], [LABEL_BINARY_CHUNK_BODY_REF] * (2 * CHUNKS))
            unpack = DetachedUnpackContext()
            for body in result.bodies:
                unpack.feed_body_non_atomic(body)
            restored = [unpack.unpack_non_atomic(r) for r in records]
            self.assertEqual({c.body_location_atomic().path for c in restored}, set(paths))
            for hold in result.holds:
                hold.release()
        self.assertEqual(self.swap_state(kernel).held, 0, 'все скоупы закрыты')
        self.assertEqual(self.swap_state(kernel).cold_reads, reads_before, 'ни одно тело не читалось')
        self.assert_no_warnings(kernel)
