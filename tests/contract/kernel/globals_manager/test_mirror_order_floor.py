# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Страховка контейнера и поток цикла (находка 3.13t отчёта 1.15з; вердикт архитектора — (б); пакет захода 1.16).

Замок упорядочивателя волн зеркала (`globals.mirror_order`) держит поток читателя канала, пока решает волну или
слепок. Поток цикла событий поточный замок ждать не вправе (сторож этажей слоя бросает `FloorViolationError`), а
брал его в такте стока, страховке, пометках неудачного запроса, применении ответа и чтении покрытия — под нагрузкой
такт падал, и страховка терялась навсегда. По вердикту: поток цикла этот замок не ждёт — пять мест уходят в пул
потоков, покрытие и признак «ждёт слепок» публикуются неизменяемыми значениями без замка.

Держатель здесь — поток теста, держащий замок упорядочивателя так, как держал бы читатель канала."""
import asyncio

from sync.signals import ManualResetEvent
from sync.threads import spawn_thread
from tests._support.waiting import wait_until_async
from tests.contract.kernel.globals_manager._support import GlobalsAsyncContractCase
from tests.contract.sync._support import QUANTUM, deadline_sanity

#: Сколько поток-держатель не отпускает замок: заметно дольше кванта цикла и короче срока теста.
HOLD_SECONDS = 0.5


class MirrorOrderFloorTest(GlobalsAsyncContractCase):
    async def hold_order_lock(self, sequencer):
        """Поток, держащий замок упорядочивателя `HOLD_SECONDS`; вернуть его ручку, когда замок уже взят (ожидание —
        опросом из цикла: поточные примитивы из потока цикла не ждут)."""
        lock = sequencer._lock

        def holder():
            with lock.held(deadline_sanity(5.0), QUANTUM):
                ManualResetEvent(name='hold').try_wait_for(HOLD_SECONDS)

        handle = spawn_thread(holder, sanity=deadline_sanity(5.0), name='reader-like-holder')
        self.assertTrue(await wait_until_async(lock.is_held, 5.0), 'держатель не взял замок')
        return handle

    async def test_loop_reads_coverage_and_awaiting_without_waiting_for_the_reader(self):
        kernel = self.make_globals_kernel()
        sequencer = kernel.globals._sequencer
        handle = await self.hold_order_lock(sequencer)
        try:
            self.assertEqual(kernel.globals.mirror_snapshot()[3], (), 'покрытие — неизменяемый снимок, без замка')
            self.assertFalse(sequencer.awaiting)
            self.assertTrue(sequencer._lock.is_held(), 'ответ получен, пока читатель ещё держит замок')
        finally:
            await handle.result_async(deadline_sanity(5.0), QUANTUM)

    async def test_drain_tick_does_not_wait_for_the_reader_on_the_loop_thread(self):
        kernel = self.make_globals_kernel()
        handle = await self.hold_order_lock(kernel.globals._sequencer)
        try:
            await asyncio.wait_for(kernel.globals._drain_tick(False), 5.0)
        finally:
            await handle.result_async(deadline_sanity(5.0), QUANTUM)
        self.assertEqual(self.notifications(kernel, 'globals.drain_failed'), ())
