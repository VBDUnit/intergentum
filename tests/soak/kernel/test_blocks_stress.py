# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стресс и soak менеджера блоков (ТЗ 1.6 §1 «гейт»; навык `block-manager` §13) — только под `--slow`.

Стадо потоков читает блоки синхронно, пока фон (явные такты у целевого порога) и явные просьбы меняют температуру;
инварианты: ни одного порванного чтения, статистика сходится, нагрузка держится у цели без дребезга.
"""
import asyncio
import gc

from kernel.blocks import COLD, HOT
from sync.atomic import Atomic
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests._support import world
from tests.contract.kernel.block_manager._support import BlocksAsyncContractCase, HEADER, payload
from tests.contract.sync._support import QUANTUM, deadline_sanity

#: 64 потока-читателя без пауз — потолок для честного soak под GIL: каждый поток держит GIL до 5 мс (интервал
#: переключения), и при большем стаде поток цикла событий получал бы процессор реже раза в полсекунды — измерялся
#: бы не менеджер, а планировщик интерпретатора. Тысячи потоков — на свободно-поточной сборке CI (3.13t).
THREADS = 64
BLOCKS = 16
#: Размер блока ниже порога вечной холодности опоры тестов (4 КиБ): блоки меняют температуру.
SIZE = 3000
ROUNDS = 12
TARGET = 10 * SIZE
HYSTERESIS = SIZE
STRESS_DEADLINE = 300.0


class BlocksStressTest(BlocksAsyncContractCase):
    async def test_thousand_reads_under_temperature_churn(self):
        self._configure_mass()
        kernel = self.make_blocks_kernel(block_swap_target_bytes=TARGET, block_swap_hysteresis_bytes=HYSTERESIS,
                                         long_hold_threshold=1.0)
        datas = [payload(SIZE, seed=i + 1) for i in range(BLOCKS)]
        blocks = [kernel.blocks.kernel_create_block_from_bytes_atomic(d) for d in datas]
        stop = ManualResetEvent(name='stop')
        errors = []
        reads = Atomic(0)

        def reader(i):
            n = 0
            while not stop.is_set():
                index = (i * 7 + n) % BLOCKS
                offset = (n * 131 + i) % (SIZE - 300)
                view = kernel.blocks.kernel_try_read_block_atomic(blocks[index], offset, 300)
                if view is not None and bytes(view) != datas[index][offset:offset + 300]:
                    errors.append(f'reader {i}: порванное чтение блока {index} @ {offset}')
                    return
                reads.increment()
                n += 1
                world.sleep(0)               # уступить GIL: читатель системы не крутится без пауз
        threads = [spawn_thread(reader, sanity=deadline_sanity(STRESS_DEADLINE), name=f'reader-{i}', args=(i,))
                   for i in range(THREADS)]
        loads = []
        for round_ in range(ROUNDS):
            for i, block in enumerate(blocks):
                if (i + round_) % 3 == 0:
                    await kernel.blocks.kernel_request_temperature_async(block, COLD if round_ % 2 else HOT)
                view = await kernel.blocks.kernel_read_block_async(block, HEADER, 1000)
                if bytes(view) != datas[i][HEADER:HEADER + 1000]:
                    errors.append(f'async read of block {i} torn')
            report = await kernel.blocks.kernel_run_swap_cycle_async()
            loads.append(report.load)
        stop.set()
        for thread in threads:
            await thread.result_async(deadline_sanity(STRESS_DEADLINE), QUANTUM)
        self.assertEqual(errors, [])
        self.assertGreater(reads.get(), THREADS * 10)
        state = kernel.blocks.kernel_get_swap_state_atomic()
        self.assertEqual(state.blocks_total, BLOCKS)
        for load in loads[2:]:
            self.assertLessEqual(load, TARGET + SIZE, 'нагрузка ушла выше цели больше чем на один блок')
        self.assert_no_warnings(kernel)

    async def test_soak_idle_costs_nothing_and_no_flapping(self):
        kernel = self.make_blocks_kernel(block_swap_target_bytes=TARGET, block_swap_hysteresis_bytes=HYSTERESIS)
        blocks = [kernel.blocks.kernel_create_block_from_bytes_atomic(payload(SIZE, seed=i)) for i in range(BLOCKS)]
        await kernel.blocks.kernel_run_swap_cycle_async()
        for b in blocks:
            await kernel.blocks.kernel_read_block_async(b, HEADER, 100)
        await kernel.blocks.kernel_run_swap_cycle_async()
        before = kernel.blocks.kernel_get_swap_state_atomic()
        for _ in range(200):
            report = await kernel.blocks.kernel_run_swap_cycle_async()
            self.assertEqual((report.cooled, report.warmed), ((), ()), 'дребезг у цели')
        after = kernel.blocks.kernel_get_swap_state_atomic()
        self.assertEqual((before.cools, before.warms), (after.cools, after.warms))
        del blocks, b                       # `b` — переменная цикла выше: последняя сильная ссылка на блок
        gc.collect()
        report = await kernel.blocks.kernel_run_swap_cycle_async()
        self.assertEqual(report.tombstones_cleared, BLOCKS)
        self.assertEqual(self.swap_files(), [])
        self.assert_no_warnings(kernel)
