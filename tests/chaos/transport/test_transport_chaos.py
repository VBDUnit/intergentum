# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.11б §4.10: честная деградация — ребёнок умирает посреди единицы, ребёнок пишет мусор в канал, большие единицы
в обе стороны одновременно без взаимной блокировки пайпов и без лишних копий у родителя."""
import asyncio
import tracemalloc

from kernel.transport import ChildProcess, TransportClosedError, TransportProtocolError
from tests.contract.kernel.transport_075._support import TransportAsyncContractCase, as_module, payload
from tests.stand.transport._support import CHILD_DEADLINE, NATIVE_CHILD, ROOT, close_as_owner, env, within

BIG = 16 * 1024 * 1024


class TransportChaosTest(TransportAsyncContractCase):
    async def _spawn(self, kernel):
        with as_module('owner'):
            child = await ChildProcess.spawn_async(kernel, NATIVE_CHILD, cwd=ROOT, env=env(), name='chaos-child')
            link = self.transceiver(child.channel(), self.native_protocol(kernel), kernel=kernel,
                                    alive=child.alive_non_atomic, name='chaos')
        self.addAsyncCleanup(close_as_owner, child, link)
        return child, link

    async def test_child_dies_mid_unit(self):
        kernel = self.make_transport_kernel()
        child, link = await self._spawn(kernel)
        with as_module('owner'):
            await link.send_object_async({'cmd': 'die_mid_unit'})
            with self.assertRaises((TransportProtocolError, TransportClosedError)):
                await within(link.pop_object_async())
            self.assertEqual(await within(child.wait_async(CHILD_DEADLINE)), 9)

    async def test_garbage_in_channel_closes_link_but_process_stays_manageable(self):
        kernel = self.make_transport_kernel()
        child, link = await self._spawn(kernel)
        with as_module('owner'):
            await link.send_object_async({'cmd': 'garbage'})
            with self.assertRaises(TransportProtocolError) as caught:
                await within(link.pop_object_async())
            self.assertIsNotNone(caught.exception.position)
            self.assertTrue(link.is_closed)
            self.assertTrue(child.alive_non_atomic())
            self.assertTrue(await child.kill_async())
            self.assertIsNotNone(await within(child.wait_async(CHILD_DEADLINE)))

    async def big_units_both_ways(self, *, measure):
        """Большая единица от ребёнка, затем большая единица ребёнку с одновременным приёмом её зеркала; вернуть пики
        памяти приёма и отправки (`measure=False` — без `tracemalloc`, пики `None`).

        Замер пиков `tracemalloc` считает каждое выделение памяти и стоит дороже самой передачи: на свободно-поточной
        сборке 112 с против 3,5 с без него (замер гейта 1.16). Поэтому хаос-слой проверяет здесь только отсутствие
        взаимной блокировки пайпов, а пики — ночной слой (`tests/nightly/kernel/test_transport_memory_night.py`;
        вердикт архитектора к находке гейта 1.16)."""
        kernel = self.make_transport_kernel()
        child, link = await self._spawn(kernel)
        peak_receive = peak_send = None
        with as_module('owner'):
            chunk = self.hot_chunk(kernel, payload(BIG, 1))
            if measure:
                tracemalloc.start()
            try:
                # Приём большой единицы: склейка порций (1 тело) + копии границы актов порциями (мимолётные) +
                # чанк ядра из байт; пик — не больше трёх тел.
                if measure:
                    tracemalloc.reset_peak()
                    before, _ = tracemalloc.get_traced_memory()
                await link.send_object_async({'cmd': 'big', 'size': BIG})
                received = await within(link.pop_object_async(), CHILD_DEADLINE * 4)
                if measure:
                    _, peak = tracemalloc.get_traced_memory()
                    peak_receive = peak - before
                self.assertEqual(received['chunk'].size, BIG)
                del received
                # Отправка большой единицы с одновременным приёмом её зеркала: укладка (1) + граница актов (1)
                # на выходе и склейка (1) + граница (1) на входе — не больше четырёх тел разом.
                if measure:
                    tracemalloc.reset_peak()
                    before_send, _ = tracemalloc.get_traced_memory()
                echoed_task = asyncio.ensure_future(link.send_object_async({'c': chunk}))
                mirror = await within(link.pop_object_async(), CHILD_DEADLINE * 4)
                await echoed_task
                if measure:
                    _, peak = tracemalloc.get_traced_memory()
                    peak_send = peak - before_send
            finally:
                if measure:
                    tracemalloc.stop()
            self.assertEqual(bytes(mirror['c'].try_read_all())[:256], payload(BIG, 1)[:256])
        return peak_receive, peak_send

    async def test_big_units_both_ways_without_pipe_deadlock(self):
        await self.big_units_both_ways(measure=False)
