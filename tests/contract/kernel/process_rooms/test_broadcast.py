# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.5 (§1 п.8; 040 §5а): рассылка — волна во все каналы миров, пересылка мимо источника, дедуп по номеру
волны, окно по числу и возрасту, без каналов — только локальное событие, текстовый канал вверх волну не несёт,
потолок нагрузки."""
import os

from kernel.channels import BROADCAST_ARRIVED, BroadcastPayloadError
from kernel.events import FORM_SYNC
from kernel.modules.context import ModuleContext
from tests.contract.kernel.process_rooms._support import (PROTOCOL_NATIVE, PROTOCOL_TEXT, ChannelsAsyncContractCase,
                                                          Peer, Wave, as_module, wait_until, wait_until_async)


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
        wave = Wave(os.urandom(16), 'test.from_a', 'данные')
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
        waves = [Wave(os.urandom(16), f'test.w{index}', None) for index in range(4)]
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
        wave = Wave(os.urandom(16), 'test.aged', None)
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
        self.assertEqual(await peer_a.units_async(), [])

    def test_module_door_exists(self):
        for name in ('kernel_broadcast_atomic', 'kernel_try_capture_stdio_handle_atomic',
                     'kernel_check_stdio_handle_is_captured_atomic', 'kernel_has_stdio_handle_atomic',
                     'kernel_add_message_if_absent_atomic', 'kernel_create_launched_room_atomic'):
            self.assertTrue(hasattr(ModuleContext, name), name)
        self.assertFalse(hasattr(ModuleContext, 'kernel_set_global_variable_atomic'),
                         'запись в обход префикса модулям не отдаётся (ТЗ 1.14 §1 п.17)')
