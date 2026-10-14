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
        self.assertEqual({entry[0]: entry[1] for entry in snapshot.value.pairs}['gen_snap'], 'x')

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
                self.assertEqual({entry[0]: entry[1] for entry in result['pairs']}['gen_answer'], 1992)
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


class SnapshotAttributionTest(ChannelsAsyncContractCase):
    """Решение архитектора к отчёту 1.15ж, вопрос 3: слепок родителя не должен затирать свежую запись контейнера
    (сбой А) и обязан нести, кто и под каким номером писал каждое имя, чтобы потерянное удаление соседа доходило
    (сбой Б)."""

    def _container(self, **overrides):
        launch = LaunchConfiguration(root_room=ROOT_ROOM_CHANNEL)
        return self.make_channels_kernel(uplink='native', launch=launch, **overrides)

    async def test_a_parent_snapshot_does_not_overwrite_the_containers_newer_own_write(self):
        """Сбой А: контейнер записал X=2 (волна ушла к родителю), родитель снял слепок до неё — X=1 в слепке. Слепок
        не должен вернуть контейнеру X=1: родитель свою копию X=2 получит волной, а обратно её не пошлёт."""
        kernel, peer = self._container()
        parent = _announce_parent(peer)
        peer.send_object(GlobalsSnapshot((), store=parent, generation=1))
        self.assertTrue(await wait_until_async(lambda: not kernel.globals._sequencer.awaiting))
        with as_module('writer'):
            kernel.globals.kernel_global_set_atomic('echo_x', 2)
        wave = await peer.next_unit_async(lambda unit: Peer.is_wave(unit, MIRROR_WAVE))
        self.assertIsNotNone(wave, 'своя запись ушла волной вверх')
        own = tuple(kernel.globals.store_identity)
        # У родителя запись X — прежняя запись этого контейнера (её волна легла раньше): автор — контейнер.
        peer.send_object(GlobalsSnapshot((('echo_x', 1, own, wave.value.payload['generation'] - 1),), store=parent,
                                         generation=2))
        await peer.units_async(0.3)
        self.assertEqual(kernel.globals.kernel_global_get_atomic('echo_x'), 2, 'слепок не затёр свежую свою запись')

    async def test_b_a_covered_source_name_missing_from_the_snapshot_is_deleted(self):
        """Сбой Б: X пришёл волной от соседа (третьего хранилища); его удаление контейнер пропустил. Слепок родителя
        без X, покрывающий соседа до номера удаления, удаляет X; не покрывающий — не трогает (удаление ещё в пути)."""
        kernel, peer = self._container()
        parent = _announce_parent(peer)
        peer.send_object(GlobalsSnapshot((), store=parent, generation=1))
        self.assertTrue(await wait_until_async(lambda: not kernel.globals._sequencer.awaiting))
        peer.send_object(_wave(FOREIGN, 'nb_x', 'соседское', generation=3))
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('nb_x')
                                               == (True, 'соседское')))
        peer.send_object(GlobalsSnapshot((), store=parent, generation=2, frontiers=((FOREIGN, 2),)))
        await peer.units_async(0.3)
        self.assertEqual(kernel.globals.kernel_global_get_atomic('nb_x'), 'соседское', 'сосед покрыт до 2 — X не тронут')
        peer.send_object(GlobalsSnapshot((), store=parent, generation=3, frontiers=((FOREIGN, 4),)))
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('nb_x')
                                               == (False, None)), 'сосед покрыт до 4, X в слепке нет — удалено')

    async def test_the_senders_snapshot_carries_authors_and_coverage(self):
        """Отправитель: запись, пришедшая волной от чужого источника, несёт в слепке автора и его номер; своя запись —
        автора `None` и номер своей волны; покрытие называет чужой источник до применённого номера."""
        kernel, _ = self.make_channels_kernel()
        channel, peer = self.world(kernel)
        peer.send_object(_wave(FOREIGN, 'au_far', 'издалека', generation=7))
        self.assertTrue(await wait_until_async(lambda: kernel.globals.kernel_global_try_get_atomic('au_far')
                                               == (True, 'издалека')))
        with as_module('writer'):
            kernel.globals.kernel_global_set_atomic('au_mine', 'своё')
        mine = await peer.next_unit_async(lambda unit: Peer.is_wave(unit, MIRROR_WAVE)
                                          and unit.value.payload['name'] == 'au_mine')
        kernel.channels.kernel_send_globals_snapshot_atomic(channel)
        snapshot = await peer.next_unit_async(lambda unit: isinstance(unit.value, GlobalsSnapshot))
        entries = {entry[0]: entry for entry in snapshot.value.pairs}
        self.assertEqual(tuple(entries['au_far'][2]), FOREIGN)
        self.assertEqual(entries['au_far'][3], 7)
        self.assertIsNone(entries['au_mine'][2])
        self.assertEqual(entries['au_mine'][3], mine.value.payload['generation'], 'номер записи — номер её волны')
        self.assertIn((FOREIGN, 7), tuple((tuple(store), number) for store, number in snapshot.value.frontiers))
