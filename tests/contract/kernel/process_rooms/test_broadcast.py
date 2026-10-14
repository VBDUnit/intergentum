# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.5 (§1 п.8; 040 §5а): рассылка — волна во все каналы миров, пересылка мимо источника, дедуп по номеру
волны, окно по числу и возрасту, без каналов — только локальное событие, текстовый канал вверх волну не несёт,
потолок нагрузки."""

from kernel.channels import BROADCAST_ARRIVED, BroadcastPayloadError
from kernel.events import FORM_SYNC
from kernel.modules.context import ModuleContext
from tests._support import world
from tests._support.messages import token_bytes
from tests.contract.kernel.process_rooms._support import (PROTOCOL_NATIVE, PROTOCOL_TEXT, ChannelsAsyncContractCase,
                                                          ChannelsContractCase, Peer, Wave, as_module, wait_until,
                                                          wait_until_async)


class BroadcastTest(ChannelsAsyncContractCase):
    def _arrivals(self, kernel):
        seen = []
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(BROADCAST_ARRIVED, lambda payload: seen.append(payload) and None,
                                                  FORM_SYNC)
        return seen

    async def test_local_wave_goes_to_every_world_once_and_raises_the_event_here(self):
        kernel, up = self.make_channels_kernel(uplink=PROTOCOL_NATIVE)
        seen = self._arrivals(kernel)
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        with as_module('sender'):
            kernel.channels.kernel_broadcast_atomic('test.ping', {'n': 1})
        waves = [await peer.next_unit_async(lambda unit: Peer.is_wave(unit, 'test.ping')) for peer in (up, peer_a, peer_b)]
        self.assertTrue(all(wave is not None for wave in waves), 'вверх и в каждый канал вниз')
        self.assertEqual(len({wave.value.wave_id for wave in waves}), 1, 'одна волна — один номер')
        self.assertEqual(waves[0].value.payload, {'n': 1})
        self.assertEqual([(item.kind, item.source) for item in seen], [('test.ping', 'local')])
        for peer in (up, peer_a, peer_b):
            self.assertFalse([unit for unit in await peer.units_async() if Peer.is_wave(unit)], 'ровно одна копия на канал')
        self.assert_no_warnings(kernel)

    async def test_arrival_is_relayed_everywhere_but_back_and_duplicates_are_silent(self):
        kernel, up = self.make_channels_kernel(uplink=PROTOCOL_NATIVE)
        seen = self._arrivals(kernel)
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        wave = Wave(token_bytes(), 'test.from_a', 'данные')
        peer_a.send_object(wave)
        self.assertIsNotNone(await up.next_unit_async(lambda unit: Peer.is_wave(unit, 'test.from_a')), 'переслана вверх')
        self.assertIsNotNone(await peer_b.next_unit_async(lambda unit: Peer.is_wave(unit, 'test.from_a')), 'переслана соседу')
        self.assertFalse([unit for unit in await peer_a.units_async() if Peer.is_wave(unit)], 'источнику волна не возвращается')
        self.assertTrue(await wait_until_async(lambda: len(seen) == 1))
        self.assertEqual(seen[0].source, 'a')
        peer_b.send_object(wave)                                         # та же волна пришла с другой стороны
        self.assertFalse([unit for unit in await up.units_async() if Peer.is_wave(unit)], 'дубль номера — тишина')
        self.assertEqual(len(seen), 1)

    async def test_dedup_window_forgets_by_count(self):
        kernel, _ = self.make_channels_kernel(broadcast_dedup_window_size=3)
        seen = self._arrivals(kernel)
        _a, peer_a = self.world(kernel, 'a')
        waves = [Wave(token_bytes(), f'test.w{index}', None) for index in range(4)]
        for wave in waves:
            peer_a.send_object(wave)
        self.assertTrue(await wait_until_async(lambda: len(seen) == 4))
        self.assertFalse(kernel.channels.dedup.contains(waves[0].wave_id), 'старейший вытеснен по числу')
        peer_a.send_object(waves[0])
        self.assertTrue(await wait_until_async(lambda: len(seen) == 5), 'забытый номер — снова новая волна')

    async def test_dedup_window_forgets_by_age(self):
        kernel, _ = self.make_channels_kernel(broadcast_dedup_window_age=0.05)
        seen = self._arrivals(kernel)
        _a, peer_a = self.world(kernel, 'a')
        wave = Wave(token_bytes(), 'test.aged', None)
        peer_a.send_object(wave)
        self.assertTrue(await wait_until_async(lambda: len(seen) == 1))
        self.assertTrue(wait_until(lambda: not kernel.channels.dedup.contains(wave.wave_id)),
                        'номер старше возраста окна забывается')

    async def test_without_channels_only_the_local_event(self):
        kernel, _ = self.make_channels_kernel()
        seen = self._arrivals(kernel)
        with as_module('sender'):
            kernel.channels.kernel_broadcast_atomic('test.alone', None)
        self.assertEqual([item.kind for item in seen], ['test.alone'])

    async def test_text_uplink_carries_no_waves(self):
        kernel, up = self.make_channels_kernel(uplink=PROTOCOL_TEXT)
        _a, peer_a = self.world(kernel, 'a')
        with as_module('sender'):
            kernel.channels.kernel_broadcast_atomic('test.down_only', None)
        self.assertIsNotNone(await peer_a.next_unit_async(lambda unit: Peer.is_wave(unit, 'test.down_only')))
        self.assertEqual(await up.units_async(), [], 'сверху не наша система — объектов вверх нет')

    async def test_payload_over_the_ceiling_is_refused_before_anything_moves(self):
        kernel, _ = self.make_channels_kernel(broadcast_max_bytes=1024)
        seen = self._arrivals(kernel)
        _a, peer_a = self.world(kernel, 'a')
        with as_module('sender'), self.assertRaises(BroadcastPayloadError):
            kernel.channels.kernel_broadcast_atomic('test.fat', 'ж' * 5000)
        self.assertEqual(seen, [])
        self.assertEqual([unit for unit in await peer_a.units_async() if Peer.is_wave(unit)], [])

    def test_module_door_exists(self):
        for name in ('kernel_broadcast_atomic', 'kernel_try_capture_stdio_handle_atomic',
                     'kernel_check_stdio_handle_is_captured_atomic', 'kernel_has_stdio_handle_atomic',
                     'kernel_add_message_if_absent_atomic', 'kernel_create_launched_room_atomic'):
            self.assertTrue(hasattr(ModuleContext, name), name)
        self.assertFalse(hasattr(ModuleContext, 'kernel_set_global_variable_atomic'),
                         'запись в обход префикса модулям не отдаётся (ТЗ 1.14 §1 п.17)')


class ReaderThreadNeverTakesTheKernelLockTest(ChannelsContractCase):
    """Синхронно (цикла нет): задачи цикла, которым нужен замок, здесь не мешают наблюдать за читателем, а замок
    держит чужой поток, как держатель «замри»."""

    def test_handler_failure_while_the_world_is_frozen_does_not_block_the_reader(self):
        """ТЗ 1.15 §1 п.29: оповещение из потока читателя (обработчик волны упал) ставится задачей цикла, а не зовётся
        из потока: пока `KernelLock` держит чужой поток, следующая волна пересылается сразу; оповещение приходит, когда
        цикл заработал и замок свободен."""
        import asyncio
        from sync.threads import spawn_thread
        from sync.signals import ManualResetEvent
        from tests.contract.sync._support import deadline_sanity
        kernel, _ = self.make_channels_kernel()
        _a, peer_a = self.world(kernel, 'a')
        _s, source = self.world(kernel, 'source')

        def boom(wave, where):
            raise RuntimeError('обработчик упал нарочно')
        kernel.channels.register_wave_handler('test.boom', boom)
        release = ManualResetEvent('test.release')
        taken = ManualResetEvent('test.taken')

        def hold():
            with kernel.lock.held('test.foreign_hold', kernel.lock.default_sanity, None):
                taken.set()
                release.try_wait_for(5.0)
        holder = spawn_thread(hold, sanity=deadline_sanity(), name='foreign_holder')
        self.assertTrue(taken.try_wait_for(2.0))
        deferred_before = kernel.deferred_tasks_count()
        source.send_object(Wave(token_bytes(), 'test.boom', {'k': 1}))
        source.send_object(Wave(token_bytes(), 'test.after', {'k': 2}))
        relayed = peer_a.next_unit(lambda unit: Peer.is_wave(unit, 'test.after'), 1.0)
        self.assertIsNotNone(relayed, 'читатель не встал на замке: следующая волна переслана, пока мир стоит')
        self.assertEqual(kernel.lock.current_operation()[0], 'test.foreign_hold', 'и замок всё ещё у чужого потока')
        self.assertFalse(self.notifications(kernel, 'channels.wave_handler_failed', 'ERROR'),
                         'оповещение под замком — значит, его ещё нет')
        self.assertGreater(kernel.deferred_tasks_count(), deferred_before, 'оповещение ждёт цикла задачей')
        release.set()
        holder.result(deadline_sanity())

        async def with_loop():
            kernel.kernel_attach_event_loop_non_atomic()
            return await wait_until_async(lambda: self.notifications(kernel, 'channels.wave_handler_failed', 'ERROR'))
        self.assertTrue(asyncio.run(with_loop()), 'после отпуска замка и старта цикла — пришло')


class NotifyFromAnyThreadTest(ChannelsContractCase):
    """ТЗ 1.15ж, пакет 3.3 (X-13г): одна дверь подсистемы «оповестить из любого потока» — пока `KernelLock` держит
    чужой поток, вызов из третьего потока возвращается сразу; оповещение приходит, когда замок свободен и цикл есть."""

    def test_notify_from_a_foreign_thread_does_not_wait_for_the_kernel_lock(self):
        import asyncio
        from kernel.notifications import SEVERITY_WARNING
        from sync.threads import spawn_thread
        from sync.signals import ManualResetEvent
        from tests.contract.sync._support import deadline_sanity
        kernel, _ = self.make_channels_kernel()
        release, taken = ManualResetEvent('test.release.3_3'), ManualResetEvent('test.taken.3_3')

        def hold():
            with kernel.lock.held('test.hold_3_3', kernel.lock.default_sanity, None):
                taken.set()
                release.try_wait_for(5.0)
        holder = spawn_thread(hold, sanity=deadline_sanity(), name='holder-3-3')
        self.assertTrue(taken.try_wait_for(2.0))
        elapsed = []

        def notify():
            started = world.monotonic()
            kernel.channels._notify_from_any_thread(SEVERITY_WARNING, 'channels.test_1992', 'из чужого потока')
            elapsed.append(world.monotonic() - started)
        spawn_thread(notify, sanity=deadline_sanity(), name='notifier-3-3').result(deadline_sanity())
        self.assertLess(elapsed[0], 0.5, 'вызов не ждал замка')
        release.set()
        holder.result(deadline_sanity())

        async def attach_and_wait():
            kernel.kernel_attach_event_loop_non_atomic()
            for _ in range(100):
                if self.notifications(kernel, 'channels.test_1992'):
                    return True
                await asyncio.sleep(0.01)
            return False
        self.assertTrue(asyncio.run(attach_and_wait()), 'оповещение пришло задачей цикла')
