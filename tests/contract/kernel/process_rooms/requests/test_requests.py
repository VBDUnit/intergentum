# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15е §3 п.1, п.4 (§2.2, §2.4, §2.12): запрос дереву с переписью по `forwarded`, дедлайн и перечень молчавших,
поздний ответ — INFO, адресный запрос по таблице, «нет маршрута» у инициатора без ожидания, потолок ящиков, запрос
без ответа, поточная тропа, настройки и инвариант."""
import asyncio
import unittest

from kernel.channels.errors import NoRouteError, RequestBoxLimitError
from kernel.channels.kinds import SCOPE_ROOT, SCOPE_TREE, SCOPE_WORLD
from kernel.channels.requests import RequestOutcome
from kernel.settings import validate_block_settings
from sync.threads import spawn_thread
from tests.contract.kernel.process_rooms.requests._support import (PROTOCOL_NATIVE, SHORT, Peer, RequestsAsyncContractCase,
                                                                   RequestsContractCase, as_module, identity, is_reply,
                                                                   is_request, reply_to, report, request, wait_until,
                                                                   wait_until_async)
from tests.contract.sync._support import deadline_sanity

A, B = identity(201), identity(202)
GRAND_1, GRAND_2 = identity(301), identity(302)


class TreeRequestTest(RequestsAsyncContractCase):
    async def _request(self, kernel, **kwargs):
        with as_module('tester'):
            return await kernel.channels.kernel_request_async('test.ping', {'n': 1}, scope=SCOPE_TREE, **kwargs)

    async def test_two_children_reply_and_outcome_is_by_world(self):
        kernel, _ = self.make_requests_kernel()
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        task = asyncio.get_running_loop().create_task(self._request(kernel))
        units = [await peer.next_unit_async(lambda unit: is_request(unit, 'test.ping')) for peer in (peer_a, peer_b)]
        self.assertTrue(all(units))
        req = units[0].value
        self.assertEqual(units[1].value.request_id, req.request_id, 'один запрос — один номер')
        self.assertEqual((req.scope, req.target, req.payload, req.reply), (SCOPE_TREE, None, {'n': 1}, True))
        self.assertEqual(req.initiator, kernel.channels.world_identity)
        self.assertGreater(req.deadline, 0)
        peer_a.send_object(reply_to(req, A, result='a-ok'))
        peer_b.send_object(reply_to(req, B, result='b-ok'))
        outcome = await task
        self.assertIsInstance(outcome, RequestOutcome)
        self.assertEqual(outcome.replies, {A: 'a-ok', B: 'b-ok'})
        self.assertEqual((outcome.missing, outcome.pending), ((), 0))
        self.assert_no_warnings(kernel)

    async def test_silent_child_is_named_by_source_at_deadline(self):
        kernel, _ = self.make_requests_kernel()
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        task = asyncio.get_running_loop().create_task(self._request(kernel, deadline=SHORT))
        req = (await peer_a.next_unit_async(lambda unit: is_request(unit, 'test.ping'))).value
        peer_a.send_object(reply_to(req, A, result=1))
        outcome = await task
        self.assertEqual(outcome.replies, {A: 1})
        self.assertEqual(outcome.missing, ('b',), 'источник канала без единого ответа')
        self.assertEqual(outcome.pending, 1)

    async def test_grandchildren_are_counted_through_forwarded(self):
        kernel, _ = self.make_requests_kernel()
        _a, peer_a = self.world(kernel, 'a')
        task = asyncio.get_running_loop().create_task(self._request(kernel))
        req = (await peer_a.next_unit_async(lambda unit: is_request(unit, 'test.ping'))).value
        peer_a.send_object(reply_to(req, A, result='a', forwarded=2))
        peer_a.send_object(reply_to(req, GRAND_1, result='g1'))
        self.assertFalse(task.done(), 'второй внук ещё не ответил')
        peer_a.send_object(reply_to(req, GRAND_2, result='g2'))
        outcome = await task
        self.assertEqual(outcome.replies, {A: 'a', GRAND_1: 'g1', GRAND_2: 'g2'})
        self.assertEqual((outcome.missing, outcome.pending), ((), 0))

    # ДЕФЕКТ ЯДРА (ТЗ 1.15ж, пакет 5.5; найден стендом трёх уровней): перепись запроса дереву ждёт
    # `received >= expected`, а `expected` растёт только из `forwarded` ответа ребёнка. Если ответ внука обогнал ответ
    # ребёнка (внук ответил быстрее, чем обработчик ребёнка дошёл до своего ответа), на этот миг `received == expected
    # == 1`, ящик считается полным, запрос возвращается с одним ответом внука, а ответ ребёнка (и его `forwarded`)
    # приходит уже поздним. Исправление — в ядре (`kernel/channels/requests.py`, `RequestBox._absorb`), не здесь.
    @unittest.expectedFailure
    async def test_a_grandchild_reply_that_overtakes_the_childs_does_not_close_the_request_early(self):
        kernel, _ = self.make_requests_kernel()
        _a, peer_a = self.world(kernel, 'a')
        task = asyncio.get_running_loop().create_task(self._request(kernel))
        req = (await peer_a.next_unit_async(lambda unit: is_request(unit, 'test.ping'))).value
        peer_a.send_object(reply_to(req, GRAND_1, result='g1'))      # внук обогнал ребёнка
        closed_early = await wait_until_async(task.done, 1.0)
        self.assertFalse(closed_early, 'ответа ребёнка ещё нет: перепись не знает, сколько ответов ждать')
        peer_a.send_object(reply_to(req, A, result='a', forwarded=1))
        outcome = await task
        self.assertEqual(outcome.replies, {A: 'a', GRAND_1: 'g1'})
        self.assertEqual((outcome.missing, outcome.pending), ((), 0))

    async def test_missing_grandchild_leaves_pending_count(self):
        kernel, _ = self.make_requests_kernel()
        _a, peer_a = self.world(kernel, 'a')
        task = asyncio.get_running_loop().create_task(self._request(kernel, deadline=SHORT))
        req = (await peer_a.next_unit_async(lambda unit: is_request(unit, 'test.ping'))).value
        peer_a.send_object(reply_to(req, A, result='a', forwarded=2))
        peer_a.send_object(reply_to(req, GRAND_1, result='g1'))
        outcome = await task
        self.assertEqual(outcome.replies, {A: 'a', GRAND_1: 'g1'})
        self.assertEqual(outcome.missing, (), 'канал ответил — молчит внук, которого по имени не знаем')
        self.assertEqual(outcome.pending, 1)

    async def test_late_reply_is_info_not_failure(self):
        kernel, _ = self.make_requests_kernel()
        _a, peer_a = self.world(kernel, 'a')
        outcome = await self._request(kernel, deadline=SHORT)
        self.assertEqual(outcome.missing, ('a',))
        req = (await peer_a.next_unit_async(lambda unit: is_request(unit, 'test.ping'))).value
        peer_a.send_object(reply_to(req, A, result='late'))
        self.assertTrue(await wait_until_async(lambda: self.notifications(kernel, 'channels.late_reply')))
        self.assert_no_warnings(kernel)

    async def test_error_reply_is_wrapped(self):
        from kernel.channels.errors import ReplyError
        kernel, _ = self.make_requests_kernel()
        _a, peer_a = self.world(kernel, 'a')
        task = asyncio.get_running_loop().create_task(self._request(kernel))
        req = (await peer_a.next_unit_async(lambda unit: is_request(unit, 'test.ping'))).value
        peer_a.send_object(reply_to(req, A, error='ValueError: плохо'))
        outcome = await task
        self.assertIsInstance(outcome.replies[A], ReplyError)
        self.assertEqual(str(outcome.replies[A]), 'ValueError: плохо')

    async def test_without_channels_tree_request_returns_empty_outcome(self):
        kernel, _ = self.make_requests_kernel()
        outcome = await self._request(kernel)
        self.assertEqual((outcome.replies, outcome.missing, outcome.pending), ({}, (), 0))

    async def test_reply_false_sends_and_returns_without_a_box(self):
        kernel, _ = self.make_requests_kernel()
        _a, peer_a = self.world(kernel, 'a')
        outcome = await self._request(kernel, reply=False)
        self.assertEqual((outcome.replies, outcome.missing, outcome.pending), ({}, (), 0))
        req = (await peer_a.next_unit_async(lambda unit: is_request(unit, 'test.ping'))).value
        self.assertFalse(req.reply)
        self.assertEqual(kernel.channels.debug_snapshot()['request_boxes'], 0)

    async def test_box_limit_refuses_the_initiator(self):
        kernel, _ = self.make_requests_kernel(request_box_limit=1)
        _a, peer_a = self.world(kernel, 'a')
        first = asyncio.get_running_loop().create_task(self._request(kernel, deadline=SHORT))
        await peer_a.next_unit_async(lambda unit: is_request(unit, 'test.ping'))
        with self.assertRaises(RequestBoxLimitError):
            await self._request(kernel)
        await first
        self.assertEqual(kernel.channels.debug_snapshot()['request_boxes'], 0, 'ящик снят по дедлайну')

    async def test_tree_request_goes_up_too(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        _a, peer_a = self.world(kernel, 'a')
        task = asyncio.get_running_loop().create_task(self._request(kernel, deadline=SHORT))
        for peer in (up, peer_a):
            self.assertIsNotNone(await peer.next_unit_async(lambda unit: is_request(unit, 'test.ping')),
                                 'во все стороны: и вверх, и вниз')
        outcome = await task
        self.assertEqual(set(outcome.missing), {'a', 'uplink'})


class WorldRequestTest(RequestsAsyncContractCase):
    async def test_world_request_is_routed_by_the_table_and_answered_once(self):
        kernel, _ = self.make_requests_kernel()
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        peer_a.send_object(report(A, (A, GRAND_1)))
        self.assertTrue(await wait_until_async(lambda: kernel.channels.route(GRAND_1) is _a))
        with as_module('tester'):
            task = asyncio.get_running_loop().create_task(kernel.channels.kernel_request_async(
                'test.read', {'offset': 0}, scope=SCOPE_WORLD, target=GRAND_1))
        req = (await peer_a.next_unit_async(lambda unit: is_request(unit, 'test.read'))).value
        self.assertEqual((req.scope, req.target), (SCOPE_WORLD, GRAND_1))
        self.assertFalse([unit for unit in await peer_b.units_async() if is_request(unit)], 'адресно — только в канал поддерева')
        peer_a.send_object(reply_to(req, GRAND_1, result=b'bytes'))
        outcome = await task
        self.assertEqual(outcome.replies, {GRAND_1: b'bytes'})
        self.assertEqual((outcome.missing, outcome.pending), ((), 0))

    async def test_world_request_to_self_is_executed_locally(self):
        kernel, _ = self.make_requests_kernel()
        seen = []

        async def handler(req, source):
            seen.append((req.payload, source))
            return 'me'
        kernel.channels.register_request_handler('test.me', handler)
        with as_module('tester'):
            outcome = await kernel.channels.kernel_request_async('test.me', 7, scope=SCOPE_WORLD,
                                                                 target=kernel.channels.world_identity)
        self.assertEqual(outcome.replies, {kernel.channels.world_identity: 'me'})
        self.assertEqual(seen, [(7, None)])

    async def test_no_route_at_root_raises_immediately(self):
        kernel, _ = self.make_requests_kernel()
        self.world(kernel, 'a')
        with as_module('tester'), self.assertRaises(NoRouteError):
            await kernel.channels.kernel_request_async('test.read', None, scope=SCOPE_WORLD, target=identity(999))

    async def test_world_request_to_unknown_goes_up_from_a_middle_node(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        with as_module('tester'):
            task = asyncio.get_running_loop().create_task(kernel.channels.kernel_request_async(
                'test.read', None, scope=SCOPE_WORLD, target=identity(999), deadline=SHORT))
        req = (await up.next_unit_async(lambda unit: is_request(unit, 'test.read'))).value
        up.send_object(reply_to(req, identity(999), result='found-above'))
        outcome = await task
        self.assertEqual(outcome.replies, {identity(999): 'found-above'})

    async def test_root_request_goes_up_until_there_is_no_uplink(self):
        """Охват «корень»: у ребёнка — вверх (идентичность корня у контейнерного ребёнка невычислима), у корня — себе."""
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        with as_module('tester'):
            task = asyncio.get_running_loop().create_task(kernel.channels.kernel_request_async(
                'test.root', 1, scope=SCOPE_ROOT, deadline=SHORT))
        req = (await up.next_unit_async(lambda unit: is_request(unit, 'test.root'))).value
        self.assertEqual((req.scope, req.target), (SCOPE_ROOT, None))
        up.send_object(reply_to(req, identity(1), result='root-says'))
        self.assertEqual((await task).replies, {identity(1): 'root-says'})

    async def test_root_request_at_the_root_is_executed_locally(self):
        root, _ = self.make_requests_kernel()

        async def handler(request, source):
            return 'me-root'
        root.channels.register_request_handler('test.root', handler)
        with as_module('tester'):
            outcome = await root.channels.kernel_request_async('test.root', 1, scope=SCOPE_ROOT)
        self.assertEqual(outcome.replies, {root.channels.world_identity: 'me-root'})

    async def test_root_request_from_above_is_misrouted(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        req = request('test.root', scope=SCOPE_ROOT, initiator=identity(1))
        up.send_object(req)
        answer = (await up.next_unit_async(lambda unit: is_reply(unit, req.request_id))).value
        self.assertTrue(answer.error.startswith('NoRouteError'), answer.error)

    async def test_world_request_requires_target(self):
        kernel, _ = self.make_requests_kernel()
        with as_module('tester'), self.assertRaises(ValueError):
            await kernel.channels.kernel_request_async('test.read', None, scope=SCOPE_WORLD)
        with as_module('tester'), self.assertRaises(ValueError):
            await kernel.channels.kernel_request_async('test.read', None, scope='children')


class ThreadPathTest(RequestsContractCase):
    """Поточная тропа: инициатор ждёт в потоке, пока цикла нет (так ждёт инициатор мирового лока под замком)."""

    def test_request_from_thread_collects_replies(self):
        kernel, _ = self.make_requests_kernel()
        _a, peer_a = self.world(kernel, 'a')

        def body():
            with as_module('tester'):
                return kernel.channels.request_from_thread('test.ping', None, scope=SCOPE_TREE)
        carrier = spawn_thread(body, sanity=deadline_sanity(), name='carrier')
        req = peer_a.next_unit(lambda unit: is_request(unit, 'test.ping')).value
        peer_a.send_object(reply_to(req, A, result='from-thread'))
        outcome = carrier.result(deadline_sanity())
        self.assertEqual(outcome.replies, {A: 'from-thread'})

    def test_request_from_thread_times_out_with_missing(self):
        kernel, _ = self.make_requests_kernel()
        self.world(kernel, 'a')

        def body():
            with as_module('tester'):
                return kernel.channels.request_from_thread('test.ping', None, scope=SCOPE_TREE, deadline=SHORT)
        outcome = spawn_thread(body, sanity=deadline_sanity(), name='carrier').result(deadline_sanity())
        self.assertEqual(outcome.missing, ('a',))


class RequestSettingsTest(RequestsContractCase):
    def test_defaults(self):
        values = validate_block_settings({})
        self.assertEqual(values['request_deadline'], 19.92)
        self.assertEqual(values['request_box_limit'], 1992)
        self.assertEqual(values['request_body_window_bytes'], 16 * 1024 * 1024)
        self.assertEqual(values['channel_body_file_ref_threshold'], 2 * values['transport_read_chunk_bytes'])
        self.assertEqual(values['channel_body_hold_deadline'], 19.92)

    def test_deadline_must_outlive_self_release(self):
        with self.assertRaises(ValueError) as caught:
            validate_block_settings({'request_deadline': 5.0, 'world_lock_self_release': 9.0,
                                     'world_lock_ack_deadline': 2.0})
        self.assertIn('request_deadline', str(caught.exception))
        self.assertIn('world_lock_self_release', str(caught.exception))


class BoxLimitRaceTest(RequestsAsyncContractCase):
    """ТЗ 1.15ж, пакет 2.5 (RQ-02/X-05): проверка потолка ящиков и занятие места неделимы — второй запрос, вставший
    между проверкой и вставкой первого, при потолке 1 отказывает, а не проходит сверх потолка."""

    async def test_a_request_interposed_between_check_and_insert_does_not_exceed_the_limit(self):
        from sync.collections_rw import ReadWriteDict
        kernel, _ = self.make_requests_kernel(request_box_limit=1)
        channels = kernel.channels
        outcomes = []

        def open_one():
            request, targets, local = channels._prepare_request('test.ping', None, SCOPE_ROOT, None, None, True)
            try:
                outcomes.append(channels._open_box(request, targets, local))
            except RequestBoxLimitError:
                outcomes.append('refused')

        class Tripping(ReadWriteDict):
            tripped = False

            def _trip(self):
                if not Tripping.tripped:
                    Tripping.tripped = True
                    open_one()                                   # «второй поток» — между проверкой и вставкой

            def size(self):
                value = super().size()                       # проверка прочитала «есть место» ...
                self._trip()                                 # ... и тут встал второй
                return value

            def try_add(self, key, value):
                self._trip()
                return super().try_add(key, value)

            def set(self, key, value):
                self._trip()
                return super().set(key, value)
        channels._boxes = Tripping('test.request_boxes')
        open_one()
        self.assertEqual(channels._boxes.size(), 1, 'ящиков не больше потолка')
        self.assertEqual(outcomes.count('refused'), 1)
        for box in outcomes:
            if box != 'refused':
                channels._close_box(box)
        self.assertEqual(channels._boxes.size(), 0)
        open_one()
        self.assertNotEqual(outcomes[-1], 'refused', 'место освободилось вместе с ящиком')
