# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Рассылка из модулей (заход К-4 ТЗ 2.6, приложение 06b §2.2–2.3): обе двери проверяют скоуп актов вызвавшего до
того, как хоть один байт лёг в очередь; `kernel_broadcast_async` — начать и дождаться записи соседям: отчёт
«передано / не удалось / не дождались», реальные часы, частичный исход — отчёт, не исключение; отмена ожидания не
отменяет запись.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio

from kernel import system_acts
from kernel.acts.errors import ActNotAllowedError
from kernel.acts.scope import allowed_acts_scope
from kernel.channels import BROADCAST_ARRIVED, BroadcastNoChannelsError, BroadcastReport
from kernel.events import FORM_SYNC
from tests.contract.kernel.process_rooms._support import (PROTOCOL_NATIVE, ChannelsAsyncContractCase, Peer, as_module,
                                                          wait_until_async)

TIMEOUT = 2.0
SHORT = 0.3


class BroadcastScopeTest(ChannelsAsyncContractCase):
    def _arrivals(self, kernel):
        seen = []
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(BROADCAST_ARRIVED, lambda payload: seen.append(payload) and None,
                                                  FORM_SYNC)
        return seen

    async def test_restricted_caller_is_refused_before_any_byte_is_queued(self):
        kernel, up = self.make_channels_kernel(uplink=PROTOCOL_NATIVE)
        seen = self._arrivals(kernel)
        channel, peer = self.world(kernel, 'a')
        with as_module('tool_module'), allowed_acts_scope(()):
            with self.assertRaises(ActNotAllowedError) as caught:
                kernel.channels.kernel_broadcast_atomic('test.refused', {'n': 1})
            with self.assertRaises(ActNotAllowedError):
                await kernel.channels.kernel_broadcast_async('test.refused', {'n': 1}, timeout_sec=TIMEOUT)
        self.assertIn('stdio.write_sync', str(caught.exception))
        self.assertEqual(channel.writes_pending(), 0, 'в очереди писателя — ничего')
        self.assertFalse([unit for unit in await peer.units_async() if Peer.is_wave(unit)])
        self.assertFalse([unit for unit in await up.units_async() if Peer.is_wave(unit)])
        self.assertEqual(seen, [], 'локальное событие «прибыла» не родилось')

    async def test_unrestricted_and_external_callers_pass(self):
        kernel, _ = self.make_channels_kernel()
        _channel, peer = self.world(kernel, 'a')
        with as_module('handler_module'):
            kernel.channels.kernel_broadcast_atomic('test.free', None)
        with as_module('tool_module'), allowed_acts_scope(('*',)):
            kernel.channels.kernel_broadcast_atomic('test.external', None)
        kinds = [unit.value.kind for unit in await peer.units_async() if Peer.is_wave(unit)]
        self.assertEqual(sorted(kinds), ['test.external', 'test.free'])


class BroadcastAsyncTest(ChannelsAsyncContractCase):
    def _arrivals(self, kernel):
        seen = []
        with as_module('watcher'):
            kernel.events.kernel_subscribe_atomic(BROADCAST_ARRIVED, lambda payload: seen.append(payload) and None,
                                                  FORM_SYNC)
        return seen

    async def test_handed_to_every_neighbour_and_the_local_event_fires(self):
        kernel, up = self.make_channels_kernel(uplink=PROTOCOL_NATIVE)
        seen = self._arrivals(kernel)
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        with as_module('sender'):
            report = await kernel.channels.kernel_broadcast_async('test.ping', {'n': 1}, timeout_sec=TIMEOUT)
        self.assertIsInstance(report, BroadcastReport)
        self.assertEqual(sorted(report.handed), ['a', 'b', 'uplink'])
        self.assertEqual((report.failed, report.timed_out), ((), ()))
        self.assertTrue(report.complete)
        for peer in (up, peer_a, peer_b):
            wave = await peer.next_unit_async(lambda unit: Peer.is_wave(unit, 'test.ping'))
            self.assertIsNotNone(wave)
            self.assertEqual(wave.value.wave_id, report.wave_id)
        self.assertEqual([(item.kind, item.source) for item in seen], [('test.ping', 'local')])
        self.assert_no_warnings(kernel)

    async def test_frozen_neighbour_times_out_others_are_handed(self):
        kernel, _ = self.make_channels_kernel()
        channel_a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        channel_a.endpoint.write_gate = False                 # писатель «a» стоит: собеседник не читает
        started = system_acts.monotonic()
        with as_module('sender'):
            report = await kernel.channels.kernel_broadcast_async('test.slow', None, timeout_sec=SHORT)
        self.assertGreaterEqual(system_acts.monotonic() - started, SHORT)
        self.assertEqual(report.handed, ('b',))
        self.assertEqual(report.timed_out, ('a',))
        self.assertEqual(report.failed, ())
        self.assertFalse(report.complete)
        self.assertIsNotNone(await peer_b.next_unit_async(lambda unit: Peer.is_wave(unit, 'test.slow')))
        channel_a.endpoint.write_gate = True                   # запись из очереди не снята: писатель допишет
        self.assertIsNotNone(await peer_a.next_unit_async(lambda unit: Peer.is_wave(unit, 'test.slow')))

    async def test_channel_closed_before_is_failed_and_after_wakes_the_waiter(self):
        kernel, _ = self.make_channels_kernel()
        channel_a, _peer_a = self.world(kernel, 'a')
        channel_b, peer_b = self.world(kernel, 'b')
        channel_a.close()
        self.assertTrue(await wait_until_async(lambda: channel_a.is_closed))
        with as_module('sender'):
            report = await kernel.channels.kernel_broadcast_async('test.closed', None, timeout_sec=TIMEOUT)
        self.assertEqual(report.handed, ('b',))
        self.assertEqual([name for name, _reason in report.failed], ['a'])
        self.assertIn('закрыт', report.failed[0][1])
        channel_b.endpoint.write_gate = False
        started = system_acts.monotonic()
        with as_module('sender'):
            task = asyncio.ensure_future(kernel.channels.kernel_broadcast_async('test.late', None, timeout_sec=TIMEOUT))
        await asyncio.sleep(SHORT / 3)
        channel_b.close()
        report = await task
        self.assertLess(system_acts.monotonic() - started, TIMEOUT, 'закрытие после постановки будит ждущего до срока')
        self.assertEqual(sorted(name for name, _reason in report.failed), ['a', 'b'], '«a» всё ещё закрыт — снова «не удалось»')
        self.assertEqual(report.timed_out, ())

    async def test_no_channels_is_an_error_and_bad_timeout_is_refused(self):
        kernel, _ = self.make_channels_kernel()
        seen = self._arrivals(kernel)
        with as_module('sender'):
            with self.assertRaises(BroadcastNoChannelsError):
                await kernel.channels.kernel_broadcast_async('test.alone', None, timeout_sec=TIMEOUT)
            self.assertEqual(seen, [], 'без соседей волна не начинается: и локального события нет')
            for bad in (0, -1, None, 'x'):
                with self.subTest(bad=bad), self.assertRaises((ValueError, TypeError)):
                    await kernel.channels.kernel_broadcast_async('test.alone', None, timeout_sec=bad)

    async def test_cancelled_waiter_does_not_cancel_the_write(self):
        kernel, _ = self.make_channels_kernel()
        channel_a, peer_a = self.world(kernel, 'a')
        channel_a.endpoint.write_gate = False
        with as_module('sender'):
            task = asyncio.ensure_future(kernel.channels.kernel_broadcast_async('test.cancel', None, timeout_sec=TIMEOUT))
        await asyncio.sleep(SHORT / 3)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        channel_a.endpoint.write_gate = True
        self.assertIsNotNone(await peer_a.next_unit_async(lambda unit: Peer.is_wave(unit, 'test.cancel')),
                             'байты в очереди остались — писатель дописал')

    async def test_timeout_runs_on_real_clock_through_the_world_pause(self):
        kernel, _ = self.make_channels_kernel()
        channel_a, _peer_a = self.world(kernel, 'a')
        channel_a.endpoint.write_gate = False
        kernel.globals.kernel_pause_world_atomic()
        self.addCleanup(lambda: kernel.globals.kernel_resume_world_atomic() if kernel.is_alive() else None)
        started = system_acts.monotonic()
        with as_module('sender'):
            report = await kernel.channels.kernel_broadcast_async('test.paused', None, timeout_sec=SHORT)
        self.assertEqual(report.timed_out, ('a',))
        self.assertLess(system_acts.monotonic() - started, SHORT * 4, 'срок на паузе мира тикает: часы реальные')
