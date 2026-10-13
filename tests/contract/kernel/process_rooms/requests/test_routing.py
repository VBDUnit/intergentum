# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15е §3 п.3 (§2.5): доклады о поддереве в обе стороны при присоединении, таблица «идентичность → канал вниз»,
пересылка доклада вверх до корня, доклад родителя задаёт соседа и признак машины у канала вверх, `route`, отсоединение
(атомарное и по закрытию канала) — доклад `detached` и таблица без поддерева, идентичность мира у менеджера каналов."""
import asyncio

from kernel.channels.kinds import REPORT_ATTACHED, REPORT_DETACHED
from kernel.channels.routing import ROUTE_SELF, ROUTE_UP
from tests.contract.kernel.process_rooms.requests._support import (PROTOCOL_NATIVE, RequestsAsyncContractCase,
                                                                   RequestsContractCase, identity, is_report, report,
                                                                   wait_until, wait_until_async)

PARENT = identity(101)
A, GRAND = identity(201), identity(301)


class IdentityTest(RequestsContractCase):
    def test_world_identity_lives_at_channels_and_lock_delegates(self):
        kernel, _ = self.make_requests_kernel()
        me = kernel.channels.world_identity
        self.assertEqual(me, tuple(kernel.globals.store_identity) + (me[-1],))
        self.assertEqual(kernel.world_lock.world_identity, me)
        self.assertEqual(kernel.channels.world_identity_value(), me.text, 'в нагрузках — текст (вердикт 2.11)')


class ReportsTest(RequestsAsyncContractCase):
    async def test_parent_reports_itself_down_on_attach(self):
        kernel, _ = self.make_requests_kernel()
        channel, peer_a = self.world(kernel, 'a')
        unit = await peer_a.next_unit_async(lambda u: is_report(u, REPORT_ATTACHED))
        self.assertIsNotNone(unit)
        self.assertEqual(unit.value.world, kernel.channels.world_identity)
        self.assertEqual(unit.value.worlds, (kernel.channels.world_identity,))
        self.assertTrue(unit.value.same_machine, 'канал вниз в памяти — процесс на этой машине по умолчанию')
        self.assertIsNone(channel.peer_identity, 'ребёнок ещё не доложился')

    async def test_child_reports_its_subtree_up_at_start(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        unit = await up.next_unit_async(lambda u: is_report(u, REPORT_ATTACHED))
        self.assertEqual(unit.value.world, kernel.channels.world_identity)
        self.assertEqual(unit.value.worlds, (kernel.channels.world_identity,))
        self.assertIsNone(unit.value.same_machine, 'ребёнок не знает, где родитель')

    async def test_report_from_below_fills_table_and_is_forwarded_up(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        await up.next_unit_async(lambda u: is_report(u))
        channel, peer_a = self.world(kernel, 'a')
        peer_a.send_object(report(A, (A, GRAND)))
        forwarded = await up.next_unit_async(lambda u: is_report(u, REPORT_ATTACHED))
        self.assertEqual((forwarded.value.world, forwarded.value.worlds), (A, (A, GRAND)), 'тот же доклад — вверх')
        self.assertIs(kernel.channels.route(A), channel)
        self.assertIs(kernel.channels.route(GRAND), channel)
        self.assertEqual(channel.peer_identity, A)
        self.assertEqual(kernel.channels.subtree(), frozenset({kernel.channels.world_identity, A, GRAND}))
        self.assertIs(kernel.channels.route(kernel.channels.world_identity), ROUTE_SELF)
        self.assertIs(kernel.channels.route(identity(999)), ROUTE_UP, 'не моё, канал вверх есть')

    async def test_root_without_route_answers_none(self):
        kernel, _ = self.make_requests_kernel()
        self.world(kernel, 'a')
        self.assertIsNone(kernel.channels.route(identity(999)))
        self.assertIs(kernel.channels.route(kernel.channels.world_identity), ROUTE_SELF)

    async def test_report_from_above_sets_peer_but_not_the_table(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        uplink = kernel.channels.uplink
        self.assertFalse(uplink.same_machine, 'до доклада родителя — байтами')
        up.send_object(report(PARENT, same_machine=True))
        self.assertTrue(await wait_until_async(lambda: uplink.peer_identity == PARENT))
        self.assertTrue(uplink.same_machine)
        self.assertIs(kernel.channels.route(PARENT), ROUTE_UP, 'родитель не в таблице — вверх')
        self.assertNotIn(PARENT, kernel.channels.subtree())
        self.assertFalse([u for u in await up.units_async(0.1) if is_report(u, REPORT_ATTACHED) and u.value.world == PARENT],
                         'доклад родителя обратно не пересылается')

    async def test_parent_report_already_in_the_pipe_before_start_marks_the_uplink(self):
        """Настоящий ребёнок читает доклад родителя из трубы, заполненной до его старта: поток-читатель канала вверх
        стартует в конструкторе — доклад не должен быть принят за доклад снизу (стенд 1.15е нашёл: флаг «та же
        машина» не ставился, родитель попадал в таблицу поддерева)."""
        from kernel.serialization.structural import DetachedUnpackContext, PackModes, RECIPIENT_PROCESS_WITH_KERNEL
        from kernel.transport import NativeTransportProtocol
        from tests.contract.kernel.process_rooms._support import memory_endpoint_pair
        kernel_side, parent_side = memory_endpoint_pair('early')
        encoder = NativeTransportProtocol(pack_modes=PackModes(recipient=RECIPIENT_PROCESS_WITH_KERNEL),
                                          unpack_context=DetachedUnpackContext())
        data, _holds = encoder.encode_object(report(PARENT, same_machine=True))
        parent_side.write_all(data)                         # доклад лежит в трубе раньше рождения ядра
        kernel, _ = self.make_requests_kernel(uplink=PROTOCOL_NATIVE, uplink_endpoint=kernel_side)
        uplink = kernel.channels.uplink
        self.assertTrue(await wait_until_async(lambda: uplink.peer_identity == PARENT))
        self.assertTrue(uplink.same_machine, 'доклад родителя — про канал вверх, даже прочитанный до присвоения поля')
        self.assertNotIn(PARENT, kernel.channels.subtree(), 'родитель — не поддерево')
        self.assertIs(kernel.channels.route(PARENT), ROUTE_UP)

    async def test_atomic_detach_reports_detached_up_and_clears_table(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        await up.next_unit_async(lambda u: is_report(u))
        channel, peer_a = self.world(kernel, 'a')
        peer_a.send_object(report(A, (A, GRAND)))
        await up.next_unit_async(lambda u: is_report(u, REPORT_ATTACHED))
        kernel.channels.kernel_detach_world_channel_atomic('a')
        channel.close()
        detached = await up.next_unit_async(lambda u: is_report(u, REPORT_DETACHED))
        self.assertEqual(set(detached.value.worlds), {A, GRAND})
        self.assertEqual(detached.value.world, kernel.channels.world_identity)
        self.assertIs(kernel.channels.route(A), ROUTE_UP)
        self.assertEqual(kernel.channels.subtree(), frozenset({kernel.channels.world_identity}))

    async def test_channel_closed_by_peer_reports_detached(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        await up.next_unit_async(lambda u: is_report(u))
        _channel, peer_a = self.world(kernel, 'a')
        peer_a.send_object(report(A))
        await up.next_unit_async(lambda u: is_report(u, REPORT_ATTACHED))
        peer_a.close()
        detached = await up.next_unit_async(lambda u: is_report(u, REPORT_DETACHED))
        self.assertEqual(detached.value.worlds, (A,))
        self.assertTrue(await wait_until_async(lambda: kernel.channels.route(A) is ROUTE_UP))

    async def test_debug_snapshot_shows_subtree(self):
        kernel, _ = self.make_requests_kernel()
        _channel, peer_a = self.world(kernel, 'a')
        peer_a.send_object(report(A))
        self.assertTrue(await wait_until_async(lambda: A in kernel.channels.subtree()))
        snapshot = kernel.channels.debug_snapshot()
        self.assertIn('subtree', snapshot)
        self.assertIn('request_boxes', snapshot)
