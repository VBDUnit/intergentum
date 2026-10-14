# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15 §3 «1.15д» п.1–3 (сторона родителя; §1 п.21–22; записка §9.2): сквозной контекст командует зеркалам в
дочерних мирах объектами каскада (создать / снять с запросом / обновить / освободить); запрос каскадирует без
изменений — «какой хочешь» остаётся «какой хочешь», что бы родитель ни снял сам, «полный» — по явной просьбе и по
интервалу головного; кадры детей ложатся записями «вложенный кадр» в следующий кадр **того** контекста, который
их заказал; родитель детей не ждёт; новая процессная комната получает «создать» при присоединении канала."""

from kernel.channels.kinds import (ACTION_CAPTURE, ACTION_CREATE, ACTION_RELEASE, ACTION_UPDATE, REQUEST_ANY, REQUEST_FULL,
                                   ChildFrame)
from kernel.entities.activity import ToolLaunchParams
from kernel.launch_config import LaunchConfiguration
from kernel.snapshots import BODIES_SKIP, FRAME_I, FRAME_P
from tests.contract.kernel.snapshots._cascade import CascadeAsyncContractCase, CascadeContractCase, is_command
from tests.contract.kernel.snapshots._support import as_module, frame_records
from tests.contract.kernel.process_rooms._support import wait_until


class BaseLossTest(CascadeContractCase):
    def test_lost_base_sends_full_to_children_with_a_warning(self):
        """ТЗ 1.15ж, пакет 6.9 (вердикт 7.2, snap-10б): база головного потеряна (журнал переполнен) — сам он снимает I,
        а детям — «полный» с WARNING: их P-линии могли опираться на кадры, ушедшие в отрезанный хвост."""
        from kernel.notifications import SEVERITY_WARNING
        kernel, _ = self.make_cascade_kernel(snapshot_journal_max_bytes=4096)
        _channel, peer = self.world(kernel, 'a')
        _room_id, root_id = self.room(kernel)
        context = self.context(kernel, notifications=False, through=True)
        context.capture_frame()
        self.commands(peer)
        for index in range(40):
            self.add(kernel, root_id, f'сообщение {index} ' + 'x' * 190)
        self.assertEqual(context.capture_frame().kind, FRAME_I, 'база потеряна — I')
        self.assertEqual([c.request for c in self.commands(peer)], [REQUEST_FULL], 'детям — «полный»')
        self.assertTrue(self.notifications(kernel, 'snapshots.base_lost', SEVERITY_WARNING))


class CascadeCommandsTest(CascadeContractCase):
    def test_through_context_mirrors_in_every_child_world_and_cascades_the_request(self):
        kernel, _ = self.make_cascade_kernel()
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        plain = self.context(kernel, notifications=False)
        plain.capture_frame()
        self.assertEqual(self.commands(peer_a), [], 'контекст без «насквозь» детей не трогает')
        context = self.context(kernel, notifications=False, through=True, bodies=BODIES_SKIP, i_frame_interval=3)
        for peer in (peer_a, peer_b):
            create = peer.next_unit(is_command(ACTION_CREATE, context.id))
            self.assertIsNotNone(create, 'каждому дочернему миру — «создать»')
            mirror = create.value.settings
            self.assertIsNone(mirror.rooms, 'выборка зеркала — весь мир ребёнка')
            self.assertTrue(mirror.through, 'внукам каскадирует ребёнок')
            self.assertIsNone(mirror.i_frame_interval, 'собственного интервала I у зеркала нет')
            self.assertEqual((mirror.bodies, mirror.notifications), (BODIES_SKIP, False), 'остальное — как у головного')
        frame = context.capture_frame()                                   # первый кадр: сам снял I …
        self.assertEqual(frame.kind, FRAME_I)
        self.assertEqual([c.request for c in self.commands(peer_a)], [REQUEST_ANY],
                         '… а детям ушло «какой хочешь»: запрос каскадирует, не результат')
        self.assertEqual(context.capture_frame().kind, FRAME_P)
        self.assertEqual([c.request for c in self.commands(peer_b)], [REQUEST_ANY, REQUEST_ANY])
        self.assertEqual(context.capture_frame().kind, FRAME_P)
        self.assertEqual(context.capture_frame().kind, FRAME_I, 'четвёртый кадр — I по интервалу головного (1, 4, 7, …)')
        self.assertEqual([c.request for c in self.commands(peer_a)], [REQUEST_ANY, REQUEST_ANY, REQUEST_FULL],
                         'интервал — настройка головного: детям на этом кадре «полный»')
        context.capture_i_frame()
        self.assertEqual([c.request for c in self.commands(peer_a)], [REQUEST_FULL])
        self.assertIsNotNone(context.try_capture_p_frame())
        self.assertEqual([c.request for c in self.commands(peer_a)], [REQUEST_ANY])
        context.update_settings(i_frame_interval=None, facts_period=0.5)
        update = peer_b.next_unit(is_command(ACTION_UPDATE, context.id))
        self.assertEqual(update.value.changes, {'i_frame_interval': None, 'facts_period': 0.5})
        self.release(kernel, context)
        for peer in (peer_a, peer_b):
            self.assertIsNotNone(peer.next_unit(is_command(ACTION_RELEASE, context.id)))
        self.assert_no_warnings(kernel)

    def test_no_base_no_command(self):
        kernel, _ = self.make_cascade_kernel()
        _a, peer_a = self.world(kernel, 'a')
        context = self.context(kernel, notifications=False, through=True)
        peer_a.next_unit(is_command(ACTION_CREATE))
        self.assertIsNone(context.try_capture_p_frame(), 'базы нет — кадра нет')
        self.assertEqual(self.commands(peer_a), [], '… и команды детям нет')

    def test_new_child_world_gets_create_when_its_channel_is_attached(self):
        kernel, _ = self.make_cascade_kernel()
        context = self.context(kernel, notifications=False, through=True)
        other = self.context(kernel, notifications=False)
        _late, peer_late = self.world(kernel, 'late')
        creates = [c for c in self.commands(peer_late) if c.action == ACTION_CREATE]
        self.assertEqual([c.context_id for c in creates], [context.id], 'ядро помнит сквозные контексты; обычный — нет')
        self.release(kernel, other)

    def test_selection_of_rooms_limits_the_cascade(self):
        launch = LaunchConfiguration.parse(['--root_room=channel'])
        kernel, _ = self.make_cascade_kernel(launch=launch)
        self.register(kernel, 'child_root')
        with as_module('tester'):
            first = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('child_root', ()), 'process')
            second = kernel.activities.kernel_create_tool_room_atomic(None, ToolLaunchParams('child_root', ()), 'process')
        _c1, peer_first = self.world(kernel, first.value, first)
        _c2, peer_second = self.world(kernel, second.value, second)
        _c3, peer_plain = self.world(kernel, 'plain')
        narrow = self.context(kernel, notifications=False, through=True, rooms=(first,))
        self.assertIsNotNone(peer_first.next_unit(is_command(ACTION_CREATE, narrow.id)))
        self.assertEqual(self.commands(peer_second), [], 'комната вне выборки — зеркала нет')
        self.assertEqual(self.commands(peer_plain), [], 'канал не из выборки — тоже')
        wide = self.context(kernel, notifications=False, through=True)
        for peer in (peer_first, peer_second, peer_plain):
            self.assertIsNotNone(peer.next_unit(is_command(ACTION_CREATE, wide.id)), 'весь мир — все каналы вниз')


class ChildFramesTest(CascadeAsyncContractCase):
    async def _parent(self):
        kernel, _ = self.make_cascade_kernel()
        channel, peer = self.world(kernel, 'child')
        first = self.context(kernel, notifications=False, through=True)
        second = self.context(kernel, notifications=False, through=True)
        first.capture_frame()
        second.capture_frame()
        await peer.units_async(0.1)                                      # команды «создать» и «снять» — в сторону
        return kernel, channel, peer, first, second

    @staticmethod
    def _nested(frame):
        return tuple(record for record in frame.records if record.label == frame_records.LABEL_CHILD_FRAME)

    async def test_child_frames_go_to_the_commanding_context_only_and_the_parent_does_not_wait(self):
        kernel, channel, peer, first, second = await self._parent()
        before = first.try_capture_p_frame()
        self.assertTrue(before.is_degenerate, 'кадра ребёнка ещё нет — родитель не ждёт')
        peer.send_object(ChildFrame(first.id, FRAME_I, 1, None, b'\x19\x92' * 4))
        peer.send_object(ChildFrame(first.id, FRAME_P, 2, 1, b'\x09\x05'))
        self.assertTrue(wait_until(lambda: kernel.snapshots.journal_state().entries >= 2))
        frame = first.try_capture_p_frame()
        nested = self._nested(frame)
        self.assertEqual([(frame_records.child_frame_room(r), r.fields[2], r.fields[3], r.fields[4]) for r in nested],
                         [('child', FRAME_I, 1, None), ('child', FRAME_P, 2, 1)], 'по порядку прихода, без слияния')
        self.assertEqual(frame_records.child_frame_bytes(nested[0]), b'\x19\x92' * 4)
        self.assertTrue(second.try_capture_p_frame().is_degenerate, 'чужому контексту кадры ребёнка не достаются')
        unpacked = [v for v in self.unpack(frame.bytes) if getattr(v, 'label', None) == frame_records.LABEL_CHILD_FRAME]
        self.assertEqual(len(unpacked), 2, 'в байтах кадра — те же записи')
        self.assert_no_warnings(kernel)

    async def test_child_frame_that_arrived_before_an_i_frame_is_in_the_i_frame(self):
        kernel, channel, peer, first, second = await self._parent()
        peer.send_object(ChildFrame(first.id, FRAME_I, 1, None, b'\x05'))
        self.assertTrue(wait_until(lambda: kernel.snapshots.journal_state().entries >= 1))
        tail, full = first.capture_i_frame()
        nested_in_tail = self._nested(tail) if tail is not None else ()
        nested = nested_in_tail + self._nested(full)
        self.assertEqual(len(nested), 1, 'кадр ребёнка не теряется со сдвигом курсора при I')

    async def test_frames_for_a_released_or_unknown_context_are_dropped_silently(self):
        kernel, channel, peer, first, second = await self._parent()
        self.release(kernel, first)
        peer.send_object(ChildFrame(first.id, FRAME_I, 1, None, b'\x05'))
        peer.send_object(ChildFrame('capture_nobody', FRAME_I, 1, None, b'\x09'))
        # Шлагбаум вместо сна: кадр живого контекста идёт в том же потоке канала следом. Снимаем P-кадры живого
        # контекста, пока в них не появится его кадр, и собираем всё вложенное: два чужих кадра разобраны раньше и,
        # попади они к нему, были бы среди собранного. Счёт записей журнала шлагбаумом не годится — чужие кадры тоже
        # ложатся в журнал (без адресата), и счёт срабатывает раньше нужного кадра.
        peer.send_object(ChildFrame(second.id, FRAME_I, 1, None, b'\x77'))
        nested = []

        def arrived():
            nested.extend(self._nested(second.try_capture_p_frame()))
            return any(frame_records.child_frame_bytes(record) == b'\x77' for record in nested)
        self.assertTrue(wait_until(arrived), 'кадр живого контекста дошёл')
        self.assertEqual([frame_records.child_frame_bytes(record) for record in nested], [b'\x77'],
                         'кадры освобождённому и незнакомому контексту отброшены молча, живому достался только его')
        self.assert_no_warnings(kernel)
