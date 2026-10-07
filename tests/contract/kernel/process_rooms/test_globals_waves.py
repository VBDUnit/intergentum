# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.14 §4 п.10 (§1 п.16–18; записка §6): зеркалирование глобальных волной `global_var_changed` — уходит при
изменении, применяется только у другого хранилища, применённое не зеркалируется повторно, `kernel_*` тоже едут;
почтовый ящик заявок корню удалён."""
import importlib
import os

from kernel.globals import MIRROR_WAVE, mirror_wave_payload
from tests.contract.kernel.process_rooms._support import (ChannelsAsyncContractCase, Peer, Wave, as_module,
                                                          wait_until_async)


def _foreign_store():
    return ('чужое_хранилище', 4242, 7)


class MirroringTest(ChannelsAsyncContractCase):
    async def test_local_change_goes_out_as_a_wave_with_own_store(self):
        kernel, _ = self.make_channels_kernel()
        _child, peer = self.world(kernel)
        with as_module('writer'):
            kernel.globals.kernel_global_set_atomic('mirrored_value', 41)
        unit = await peer.next_unit_async(lambda unit: Peer.is_wave(unit, MIRROR_WAVE))
        self.assertIsNotNone(unit, 'изменение уехало волной')
        payload = unit.value.payload
        self.assertEqual(payload['store'], kernel.globals.store_identity)
        self.assertEqual((payload['name'], payload['value'], payload['deleted']), ('mirrored_value', 41, False))

    async def test_foreign_wave_is_applied_and_not_mirrored_again(self):
        kernel, _ = self.make_channels_kernel()
        _first, first_peer = self.world(kernel, 'first')
        _second, second_peer = self.world(kernel, 'second')
        wave = Wave(os.urandom(16), MIRROR_WAVE, mirror_wave_payload(_foreign_store(), 'from_container', 'привет'))
        first_peer.send_object(wave)
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('from_container')
                                   == (True, 'привет')), 'чужое хранилище — применено')
        waves = [unit for unit in await second_peer.units_async(0.5) if Peer.is_wave(unit, MIRROR_WAVE)]
        self.assertEqual([unit.value.wave_id for unit in waves], [wave.wave_id],
                         'соседу — только пересланная исходная волна, своей новой нет')

    async def test_kernel_names_ride_the_mirror_too(self):
        kernel, _ = self.make_channels_kernel()
        _child, peer = self.world(kernel)
        peer.send_object(Wave(os.urandom(16), MIRROR_WAVE, mirror_wave_payload(_foreign_store(), 'kernel_pause', True)))
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('kernel_pause') == (True, True)),
                        'пауза доезжает в мир с другим хранилищем зеркалом')

    async def test_own_store_wave_is_not_applied(self):
        kernel, _ = self.make_channels_kernel()
        _child, peer = self.world(kernel)
        own = mirror_wave_payload(kernel.globals.store_identity, 'same_store_value', 'не применять')
        peer.send_object(Wave(os.urandom(16), MIRROR_WAVE, own))
        self.assertTrue(await wait_until_async(lambda: kernel.channels.dedup.size() >= 1))
        self.assertEqual(kernel.globals.kernel_global_try_get_atomic('same_store_value'), (False, None),
                         'физика сегмента уже всё сделала — повторной записи нет')

    async def test_foreign_deletion_is_applied(self):
        kernel, _ = self.make_channels_kernel()
        with as_module('writer'):
            kernel.globals.kernel_global_set_atomic('doomed', 1)
        _child, peer = self.world(kernel)
        peer.send_object(Wave(os.urandom(16), MIRROR_WAVE,
                              mirror_wave_payload(_foreign_store(), 'doomed', deleted=True)))
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('doomed') == (False, None)))


class MailboxGoneTest(ChannelsAsyncContractCase):
    def test_the_temporary_mailbox_is_removed(self):
        requests = importlib.import_module('kernel.acts.builtin.global.requests')
        self.assertFalse(hasattr(requests, 'SharedMailboxTransport'), 'временный почтовый ящик 1.8 удалён')
        layout = importlib.import_module('kernel.acts.builtin.global.layout')
        self.assertFalse(hasattr(layout, 'FAT_REQUESTED'), 'статуса «заявлено» на доске больше нет')


class EarlySnapshotTest(ChannelsAsyncContractCase):
    async def test_snapshot_waiting_in_the_uplink_before_the_kernel_is_built_is_applied(self):
        """Поток-читатель канала вверх стартует при сборке ядра; слепок контейнеру едет сразу за заказом комнаты —
        он может лежать в канале раньше, чем подсистема глобальных зарегистрировала свой обработчик. Регистрация —
        до канала: ранняя единица не теряется «незнакомым объектом»."""
        from kernel.channels import UplinkSpec
        from kernel.channels.kinds import GlobalsSnapshot
        from kernel.kernel import Kernel
        from kernel.serialization.structural import DetachedUnpackContext, PackModes, RECIPIENT_PROCESS_WITH_KERNEL
        from kernel.transport import NativeTransportProtocol
        from tests.contract.kernel.process_rooms._support import memory_endpoint_pair, settings
        protocol = NativeTransportProtocol(pack_modes=PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL),
                                           unpack_context=DetachedUnpackContext())
        data, _holds = protocol.encode_object(GlobalsSnapshot((('early_bird', 'успел'),)))
        kernel_side, peer_side = memory_endpoint_pair('early')
        peer_side.write_all(data)                                # до сборки ядра — уже в канале
        kernel = Kernel(settings=settings(block_swap_dir=self._tmp_dir()),
                        uplink=UplinkSpec('native', endpoint=kernel_side))
        self.addCleanup(lambda: kernel.shutdown() if kernel.is_alive() else None)
        self.assertTrue(await wait_until_async(
            lambda: kernel.globals.kernel_global_try_get_atomic('early_bird') == (True, 'успел')))
        self.assertFalse(self.notifications(kernel, 'channels.unknown_object'), 'обработчик уже был на месте')
