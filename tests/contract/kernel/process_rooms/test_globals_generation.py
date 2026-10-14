# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15ж, пакет 6.6 (вердикт 6.2; остаток CH-02): поколение зеркала глобальных.

Счётчик поколений живёт в шапке сегмента обычного хранилища (писателей много — процессы одной машины), растёт под
межпроцессным замком в той же критической секции, что и изменение, и только у изменений, которые уходят волной
(своих, не значений хранилища, не применённых из волны). Ядерное хранилище считает тем же счётчиком: волна несёт
идентичность пары хранилищ. Каждая волна несёт поколение после записи; слепок контейнеру — пары и поколение одним
захватом. Получатель применяет изменение имени только новее уже применённого; контейнер до слепка волны своего
родителя копит, после слепка применяет только новее слепка; дыра в нумерации, не закрывшаяся за срок, — запрос
слепка слоем запросов у корня хранилища-источника; после инициализации контейнер сам спрашивает у корня текущее
поколение (страховка)."""
from kernel.channels.kinds import REPORT_ATTACHED, GlobalsSnapshot, SubtreeReport, WorldReply, WorldRequest
from kernel.channels.scopes import SCOPE_WORLD
from kernel.globals import (GLOBALS_SNAPSHOT_REQUEST, MIRROR_WAVE, mirror_wave_payload, store_root_identity)
from kernel.launch_config import ROOT_ROOM_CHANNEL, LaunchConfiguration
from tests._support.messages import token_bytes
from tests.contract.kernel.process_rooms._support import (ChannelsAsyncContractCase, Peer, Wave, as_module,
                                                          wait_until_async)

#: Чужое хранилище-источник (контейнер), его корень — мир с pid корня.
FOREIGN = ('fm_foreign_0905', 1992, 905)
GAP_TIMEOUT = 0.2


def _waves(units):
    return [unit.value.payload for unit in units if Peer.is_wave(unit, MIRROR_WAVE)]


def _wave(store, name, value=None, *, generation, deleted=False):
    return Wave(token_bytes(), MIRROR_WAVE, mirror_wave_payload(store, name, value, deleted, generation=generation))


def _announce_parent(peer):
    """Доклад родителя ребёнку — первая служебная единица канала: ребёнок узнаёт мир родителя и его хранилище."""
    parent_world = ('fm_parent_1992', 1992, 9, 1992)
    peer.send_object(SubtreeReport(parent_world, (parent_world,), REPORT_ATTACHED, False))
    return parent_world[:3]


def _is_request(unit, kind=GLOBALS_SNAPSHOT_REQUEST):
    return isinstance(unit.value, WorldRequest) and unit.value.kind == kind


class SenderGenerationTest(ChannelsAsyncContractCase):
    async def _collect(self, peer, count):
        out = []
        while len(out) < count:
            unit = await peer.next_unit_async(lambda unit: Peer.is_wave(unit, MIRROR_WAVE))
            self.assertIsNotNone(unit, f'дождались {len(out)} волн из {count}')
            out.append(unit.value.payload)
        return out

    async def test_every_mirrored_change_advances_the_generation_by_one(self):
        kernel, _ = self.make_channels_kernel()
        _child, peer = self.world(kernel)
        with as_module('writer'):
            kernel.globals.kernel_global_set_atomic('gen_a', 1)
            kernel.globals.kernel_global_set_atomic('local_gen_skip', 'машина')     # значение хранилища — мимо
            kernel.globals.kernel_global_set_atomic('gen_b', 2)
            kernel.globals.kernel_global_increment_atomic('gen_b')
            kernel.globals.kernel_global_delete_atomic('gen_a')
            kernel.globals.kernel_global_delete_atomic('gen_absent')                # не было — изменения нет
            kernel.globals.kernel_global_compare_exchange_atomic('gen_b', 'не то', 9)   # не совпало — нет
        kernel.globals.kernel_set_global_variable_atomic('kernel_gen_flag', 0x7C8)   # ядерное — тем же счётчиком
        waves = await self._collect(peer, 5)
        self.assertEqual([wave['name'] for wave in waves], ['gen_a', 'gen_b', 'gen_b', 'gen_a', 'kernel_gen_flag'])
        generations = [wave['generation'] for wave in waves]
        self.assertEqual(generations, list(range(generations[0], generations[0] + 5)), 'без дыр и повторов')
        self.assertEqual([u for u in await peer.units_async(0.3) if Peer.is_wave(u, MIRROR_WAVE)], [])

    async def test_the_snapshot_carries_the_store_and_the_generation_of_the_last_wave(self):
        kernel, _ = self.make_channels_kernel()
        channel, peer = self.world(kernel)
        with as_module('writer'):
            kernel.globals.kernel_global_set_atomic('gen_snap', 'x')
        wave = await peer.next_unit_async(lambda unit: Peer.is_wave(unit, MIRROR_WAVE))
        kernel.channels.kernel_send_globals_snapshot_atomic(channel)
        snapshot = await peer.next_unit_async(lambda unit: isinstance(unit.value, GlobalsSnapshot))
        self.assertEqual(snapshot.value.store, kernel.globals.store_identity)
        self.assertEqual(snapshot.value.generation, wave.value.payload['generation'])
        self.assertEqual(dict(snapshot.value.pairs)['gen_snap'], 'x')

    async def test_the_store_root_answers_a_snapshot_request(self):
        kernel, _ = self.make_channels_kernel()
        _child, peer = self.world(kernel)
        with as_module('writer'):
            kernel.globals.kernel_global_set_atomic('gen_answer', 1992)
        wave = await peer.next_unit_async(lambda unit: Peer.is_wave(unit, MIRROR_WAVE))
        current = wave.value.payload['generation']
        me = kernel.channels.world_identity
        initiator = ('fm_child_0509', 905, 9, 905)
        for since, full in ((None, True), (current - 1, True), (current, False)):
            request = WorldRequest(token_bytes(), initiator, SCOPE_WORLD, me, GLOBALS_SNAPSHOT_REQUEST,
                                   {'store': tuple(kernel.globals.store_identity), 'since': since}, 5.0, True)
            peer.send_object(request)
            reply = await peer.next_unit_async(lambda unit: isinstance(unit.value, WorldReply)
                                               and unit.value.request_id == request.request_id)
            self.assertIsNotNone(reply, f'ответ на since={since}')
            self.assertIsNone(reply.value.error)
            result = reply.value.result
            self.assertEqual((tuple(result['store']), result['generation']), (kernel.globals.store_identity, current))
            if full:
                self.assertEqual(dict(result['pairs'])['gen_answer'], 1992)
            else:
                self.assertIsNone(result['pairs'], 'нового с since нет — только поколение')


class ReceiverOrderTest(ChannelsAsyncContractCase):
    async def test_a_late_older_wave_of_the_same_name_does_not_win(self):
        kernel, _ = self.make_channels_kernel()
        _child, peer = self.world(kernel)
        peer.send_object(_wave(FOREIGN, 'order_x', 'новое', generation=2))
        peer.send_object(_wave(FOREIGN, 'order_x', 'старое', generation=1))
        peer.send_object(_wave(FOREIGN, 'order_y', 'своё', generation=3))
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('order_y')
                                               == (True, 'своё')))
        self.assertEqual(kernel.globals.kernel_global_get_atomic('order_x'), 'новое', 'старое пришло позже — не им')

    async def test_older_waves_of_other_names_still_apply(self):
        kernel, _ = self.make_channels_kernel()
        _child, peer = self.world(kernel)
        peer.send_object(_wave(FOREIGN, 'other_b', 2, generation=2))
        peer.send_object(_wave(FOREIGN, 'other_a', 1, generation=1))
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('other_a')
                                               == (True, 1)))
        self.assertEqual(kernel.globals.kernel_global_get_atomic('other_b'), 2)

    async def test_a_lasting_hole_asks_the_source_root_for_a_snapshot(self):
        kernel, _ = self.make_channels_kernel(globals_mirror_gap_timeout=GAP_TIMEOUT)
        _child, peer = self.world(kernel)
        root = store_root_identity(FOREIGN)
        peer.send_object(SubtreeReport(root, (root,), REPORT_ATTACHED, False))     # корень источника — за этим каналом
        peer.send_object(_wave(FOREIGN, 'hole_kept', 'a', generation=1))
        peer.send_object(_wave(FOREIGN, 'hole_doomed', 'b', generation=2))
        peer.send_object(_wave(FOREIGN, 'hole_late', 'c', generation=4))          # 3-я потерялась
        request = await peer.next_unit_async(_is_request)
        self.assertIsNotNone(request, 'дыра не закрылась за срок — запрос слепка')
        self.assertEqual(tuple(request.value.target), store_root_identity(FOREIGN))
        self.assertEqual(request.value.payload, {'store': FOREIGN, 'since': 2})
        # Источник: третья — удаление hole_doomed (оно и потерялось); слепок без него.
        peer.send_object(WorldReply(request.value.request_id, request.value.initiator, store_root_identity(FOREIGN),
                                    result={'store': FOREIGN, 'generation': 4,
                                            'pairs': (('hole_kept', 'a'), ('hole_late', 'c'))}))
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('hole_doomed')
                                               == (False, None)), 'имя источника, которого нет в слепке, — удалено')
        self.assertEqual(kernel.globals.kernel_global_get_atomic('hole_kept'), 'a')
        self.assertEqual(kernel.globals.kernel_global_get_atomic('hole_late'), 'c')
        self.assertTrue(self.notifications(kernel, 'globals.mirror_gap'), 'дыра — оповещение, не молчание')
        peer.send_object(_wave(FOREIGN, 'hole_after', 'd', generation=5))
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('hole_after')
                                               == (True, 'd')))
        self.assertEqual([u for u in await peer.units_async(GAP_TIMEOUT * 3) if _is_request(u)], [],
                         'после слепка дыры нет — повторного запроса нет')

    async def test_a_hole_that_closes_in_time_asks_nothing(self):
        kernel, _ = self.make_channels_kernel(globals_mirror_gap_timeout=GAP_TIMEOUT)
        _child, peer = self.world(kernel)
        peer.send_object(_wave(FOREIGN, 'late_one', 1, generation=1))
        peer.send_object(_wave(FOREIGN, 'late_three', 3, generation=3))
        peer.send_object(_wave(FOREIGN, 'late_two', 2, generation=2))             # два писателя — порядок любой
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('late_two')
                                               == (True, 2)))
        self.assertEqual([u for u in await peer.units_async(GAP_TIMEOUT * 3) if _is_request(u)], [])
        self.assertFalse(self.notifications(kernel, 'globals.mirror_gap'))


class ContainerSnapshotTest(ChannelsAsyncContractCase):
    """Контейнерный ребёнок (корень своего хранилища, комната по каналу): источник его слепка — хранилище родителя."""

    def _container(self, **overrides):
        launch = LaunchConfiguration(root_room=ROOT_ROOM_CHANNEL)
        kernel, peer = self.make_channels_kernel(uplink='native', launch=launch, **overrides)
        return kernel, peer

    async def test_waves_before_the_snapshot_wait_and_the_covered_ones_are_dropped(self):
        kernel, peer = self._container()
        parent = _announce_parent(peer)
        peer.send_object(_wave(parent, 'box_x', 'устарело', generation=3))
        peer.send_object(_wave(parent, 'box_gone', 'удалят', generation=4))
        peer.send_object(_wave(parent, 'box_y', 'после', generation=6))
        self.assertFalse(await wait_until_async(
            lambda: kernel.globals.kernel_global_try_get_atomic('box_y')[0], seconds=0.3),
            'до слепка волны родителя не применяются')
        peer.send_object(GlobalsSnapshot((('box_x', 'свежее'),), store=parent, generation=5))
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('box_y')
                                               == (True, 'после')), 'новее слепка — применено')
        self.assertEqual(kernel.globals.kernel_global_get_atomic('box_x'), 'свежее', 'старее слепка — отброшено')
        self.assertEqual(kernel.globals.kernel_global_try_get_atomic('box_gone'), (False, None))

    async def test_after_start_the_container_asks_the_parent_store_root_for_the_generation(self):
        kernel, peer = self._container()
        parent = _announce_parent(peer)
        peer.send_object(GlobalsSnapshot((('ins_a', 1),), store=parent, generation=7))
        request = await peer.next_unit_async(_is_request)
        self.assertIsNotNone(request, 'страховка: запрос к корню хранилища родителя')
        self.assertEqual(tuple(request.value.target), store_root_identity(parent))
        self.assertEqual(request.value.payload['store'], parent)
        peer.send_object(WorldReply(request.value.request_id, request.value.initiator, store_root_identity(parent),
                                    result={'store': parent, 'generation': 9,
                                            'pairs': (('ins_a', 2), ('ins_b', 3))}))
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('ins_b')
                                               == (True, 3)), 'у корня новее — слепок применён')
        self.assertEqual(kernel.globals.kernel_global_get_atomic('ins_a'), 2)

    async def test_the_insurance_waits_for_the_parent_report_when_the_loop_starts_first(self):
        """Цикл приклеился раньше, чем пришёл доклад родителя: страховка не теряется, а уходит, как только мир
        родителя стал известен (найдено на 3.13t — запрос падал «родитель неизвестен», а слепок потом снимал ожидание)."""
        kernel, peer = self._container()
        self.assertIsNone(await peer.next_unit_async(_is_request, seconds=0.3), 'родитель неизвестен — спросить некого')
        parent = _announce_parent(peer)
        peer.send_object(GlobalsSnapshot((('late_a', 1),), store=parent, generation=5))
        request = await peer.next_unit_async(_is_request)
        self.assertIsNotNone(request, 'страховка ушла после доклада родителя')
        self.assertEqual(tuple(request.value.target), store_root_identity(parent))
