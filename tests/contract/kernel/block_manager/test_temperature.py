# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ §3 п.2 — температура по типу хранилища; смена — `CompareExchange`; чтение, начатое до охлаждения,
завершается; проигравший нагрев выбрасывается; ни одного лока на время смены (навык `block-manager` §4,
«Ошибка 2»; арх 010 §5)."""
import asyncio
import time

from kernel.blocks import COLD, HOT, NOT_IN_RAM
from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests.contract.kernel.block_manager._support import BlocksAsyncContractCase, HEADER, payload
from tests.contract.sync._support import QUANTUM, deadline_sanity

#: Искусственная задержка каждого окна записи свопа в обработчике события: 200 мс — на порядок больше любой
#: латентности чтения под замком вместе с переключением GIL между потоками-читателями.
DELAY = 0.2
READERS = 4
#: Граница «чтение не ждало охлаждение»: половина задержки окна. Ошибка 2 проявилась бы латентностью в целое
#: окно (200 мс) и больше; всё ниже половины — шум планировщика ОС и переключений GIL на двухъядерном раннере CI
#: (замерено до 51 мс при четырёх читателях), а не ожидание. Само чтение под замком — микросекунды.
INSTANT = DELAY / 2


class TemperatureTest(BlocksAsyncContractCase):
    async def test_temperature_is_the_type_of_storage(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(1000))
        self.assertEqual(block.debug_snapshot()['storage'], 'FullBody')
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertEqual(block.debug_snapshot()['storage'], 'Header')
        self.assertFalse(block.is_hot)
        self.assertFalse(hasattr(block, 'temperature'), 'температура — тип хранилища, не отдельное поле')
        await kernel.blocks.kernel_request_temperature_async(block, HOT)
        self.assertEqual(block.debug_snapshot()['storage'], 'FullBody')
        self.assert_no_warnings(kernel)

    async def test_reads_do_not_wait_while_cooling_and_finish_from_ram(self):
        """Пока тело пишется в своп (каждое окно задержано), чтения из ОЗУ мгновенны и верны; после
        переключения — «не получилось» за шапкой, данные те же из файла."""
        kernel = self.make_blocks_kernel()
        data = payload(3000, seed=2)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        started = ManualResetEvent(name='cooling-started')
        stop = ManualResetEvent(name='stop-readers')

        def delay_window(event_payload):
            started.set()
            time.sleep(DELAY)          # оснастка теста: тормозим внешний мир, не ядро
            return None
        self.on_act(kernel, 'block.write.next', delay_window, phase='before', sync='async')
        latencies = []
        errors = []
        reads = [0]

        def reader(i):
            started.wait(deadline_sanity(), QUANTUM)
            while not stop.is_set():
                t0 = time.perf_counter()
                view = kernel.blocks.kernel_try_read_block_atomic(block, 10, 2000)
                latencies.append(time.perf_counter() - t0)
                if view is NOT_IN_RAM:
                    break
                if bytes(view) != data[10:2010]:
                    errors.append(f'reader {i}: порванное чтение')
                    break
                reads[0] += 1
                time.sleep(0)               # уступить GIL: читатель системы не крутится без пауз
        threads = [spawn_thread(reader, sanity=deadline_sanity(), name=f'reader-{i}', args=(i,)) for i in range(READERS)]
        outcome = await kernel.blocks.kernel_request_temperature_async(block, COLD)
        stop.set()
        for thread in threads:
            await thread.result_async(deadline_sanity(), QUANTUM)     # из корутины — асинхронным этажом
        self.assertTrue(outcome.accepted and outcome.changed, outcome)
        self.assertEqual(errors, [])
        self.assertGreater(reads[0], 0, 'ни одного чтения во время охлаждения — задержка не сработала')
        self.assertLess(max(latencies), INSTANT, 'чтение ждало смену температуры — Ошибка 2')
        self.assertIs(kernel.blocks.kernel_try_read_block_atomic(block, 10, 2000), NOT_IN_RAM)
        self.assertEqual(bytes(await kernel.blocks.kernel_read_block_async(block, 10, 2000)), data[10:2010])
        # Четыре читателя крутятся на атомарном чтении: поток, взявший замок, вытесняется переключением GIL, и сторож
        # удержания замка меряет вытеснение, а не работу (порог в тестах 50 мс). Канон 040 §2: единичные превышения
        # бывают из-за лагов машины — в этом тесте, и только в нём, такое оповещение не сигнал.
        self.assert_no_warnings(kernel, allowed=('kernel.lock.long_hold',))

    async def test_view_taken_before_cooling_stays_valid_after(self):
        kernel = self.make_blocks_kernel()
        data = payload(2000, seed=4)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        view = kernel.blocks.kernel_try_read_block_atomic(block, 100, 1000)
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertFalse(block.is_hot)
        self.assertEqual(bytes(view), data[100:1100])        # старый массив жив, пока его держит читатель
        self.assertTrue(view.readonly)
        self.assert_no_warnings(kernel)

    async def test_concurrent_warm_requests_switch_storage_once(self):
        """Два нагрева разом: операция одна (single-flight), переключение хранилища — одно."""
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(2000))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        before = kernel.blocks.kernel_get_swap_state_atomic()
        outcomes = await asyncio.gather(kernel.blocks.kernel_request_temperature_async(block, HOT),
                                        kernel.blocks.kernel_request_temperature_async(block, HOT),
                                        kernel.blocks.kernel_request_temperature_async(block, HOT))
        self.assertTrue(all(o.accepted for o in outcomes), outcomes)
        after = kernel.blocks.kernel_get_swap_state_atomic()
        self.assertEqual(after.warms - before.warms, 1)
        self.assertEqual(after.flips - before.flips, 1)
        self.assertTrue(block.is_hot)
        self.assert_no_warnings(kernel)

    async def test_cool_request_during_warm_is_refused_honestly(self):
        kernel = self.make_blocks_kernel()
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(payload(3000))
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        gate = ManualResetEvent(name='warm-window')

        def hold_warm(event_payload):
            gate.wait(deadline_sanity(), QUANTUM)
            return None
        self.on_act(kernel, 'block.warm', hold_warm, phase='before', sync='async')
        warming = asyncio.ensure_future(kernel.blocks.kernel_request_temperature_async(block, HOT))
        await asyncio.sleep(0)
        while block.debug_snapshot()['operation'] != 'warm':
            await asyncio.sleep(0)
        cool = await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertFalse(cool.accepted)
        self.assertIn('нагрев', cool.reason)
        gate.set()
        warmed = await warming
        self.assertTrue(warmed.accepted and warmed.changed, warmed)
        self.assertTrue(block.is_hot)
        self.assertEqual(bytes(kernel.blocks.kernel_try_read_block_atomic(block, 0, 3000)), payload(3000))
        self.assert_no_warnings(kernel)

    async def test_header_bytes_are_a_copy_of_the_body_start(self):
        kernel = self.make_blocks_kernel()
        data = payload(1000, seed=9)
        block = kernel.blocks.kernel_create_block_from_bytes_atomic(data)
        snapshot = block.debug_snapshot()
        self.assertEqual(snapshot['header_size'], HEADER)
        await kernel.blocks.kernel_request_temperature_async(block, COLD)
        self.assertEqual(bytes(kernel.blocks.kernel_try_read_block_atomic(block, 0, HEADER)), data[:HEADER])
        self.assertEqual(bytes(kernel.blocks.kernel_try_read_block_atomic(block, 5, 10)), data[5:15])
        self.assert_no_warnings(kernel)
