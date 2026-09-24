# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ §3 п.11 — стресс: потоки читают блоки, пока фон меняет температуру; ни одного порванного чтения
(навык `block-manager` §1 п.5; `general-coding` §13.4). Contract-масштаб — ≤ 64 потоков; тысячные — soak."""
import asyncio

from kernel.blocks import COLD, HOT, NOT_IN_RAM
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.kernel.block_manager._support import BlocksAsyncContractCase, HEADER, payload
from tests.contract.sync._support import QUANTUM, deadline_sanity

THREADS = 32
BLOCKS = 4
SIZE = 3000
ROUNDS = 6


class StressTest(BlocksAsyncContractCase):
    async def test_readers_never_see_torn_data_while_temperature_flips(self):
        kernel = self.make_blocks_kernel()
        datas = [payload(SIZE, seed=i + 1) for i in range(BLOCKS)]
        blocks = [kernel.blocks.kernel_create_block_from_bytes_atomic(d) for d in datas]
        stop = ManualResetEvent(name='stop')
        errors = []
        hits = [0]
        misses = [0]

        def reader(i):
            n = 0
            while not stop.is_set():
                index = (i + n) % BLOCKS
                offset = (n * 37) % (SIZE - 200)
                view = kernel.blocks.kernel_try_read_block_atomic(blocks[index], offset, 200)
                if view is NOT_IN_RAM:
                    misses[0] += 1
                    if offset + 200 <= HEADER:
                        errors.append(f'reader {i}: диапазон внутри шапки не прочитан синхронно')
                        return
                elif bytes(view) != datas[index][offset:offset + 200]:
                    errors.append(f'reader {i}: порванное чтение блока {index} @ {offset}')
                    return
                else:
                    hits[0] += 1
                n += 1
        threads = [spawn_thread(reader, sanity=deadline_sanity(), name=f'reader-{i}', args=(i,)) for i in range(THREADS)]
        for round_ in range(ROUNDS):
            for block, data in zip(blocks, datas):
                temperature = COLD if round_ % 2 == 0 else HOT
                outcome = await kernel.blocks.kernel_request_temperature_async(block, temperature)
                self.assertTrue(outcome.accepted and outcome.changed, outcome)
                self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, 100, 2000)), data[100:2100])
            await kernel.blocks.kernel_run_swap_cycle_async()
        stop.set()
        for thread in threads:
            thread.join(deadline_sanity(), QUANTUM)
        self.assertEqual(errors, [])
        self.assertGreater(hits[0], 0)
        self.assertGreater(misses[0], 0, 'читатели ни разу не застали холодный блок — стресс не состоялся')
        state = kernel.blocks.kernel_get_swap_state_atomic()
        self.assertEqual((state.cools, state.warms), (BLOCKS * ROUNDS // 2, BLOCKS * ROUNDS // 2))
        self.assert_no_warnings(kernel)

    async def test_parallel_async_reads_of_cold_blocks(self):
        kernel = self.make_blocks_kernel()
        datas = [payload(SIZE, seed=i + 11) for i in range(BLOCKS)]
        blocks = [kernel.blocks.kernel_create_block_from_bytes_atomic(d) for d in datas]
        for block in blocks:
            await kernel.blocks.kernel_request_temperature_async(block, COLD)
        reads = [kernel.blocks.kernel_read_block_async(blocks[i % BLOCKS], (i * 13) % 1000, 1500) for i in range(48)]
        results = await asyncio.gather(*reads)
        for i, view in enumerate(results):
            offset = (i * 13) % 1000
            self.assertEqual(bytes(view), datas[i % BLOCKS][offset:offset + 1500])
        self.assert_no_warnings(kernel)
