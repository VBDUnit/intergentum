# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""ТЗ 1.15е §3 п.2 (§2.6): сторона получателя — ядро с каналом вверх, родителя изображает `Peer`: обычный обработчик
отвечает результатом и числом пересылок; падение, дедлайн, незнакомый вид — ошибка в ответе и WARNING; `reply=False`
— тишина; поточный обработчик с отложенным ответчиком отвечает позже из другого потока и пересылает сам; адресный
запрос себе исполняется, чужому — вверх или «нет маршрута»; ответы чужим инициаторам идут по маршруту."""
import asyncio

from kernel.channels.kinds import SCOPE_TREE, SCOPE_WORLD, WorldReply
from sync.async_floor import AsyncManualResetEvent
from sync.threads import spawn_thread
from tests.contract.kernel.process_rooms.requests._support import (PROTOCOL_NATIVE, SHORT, RequestsAsyncContractCase,
                                                                   identity, is_reply, is_request, reply_to, report,
                                                                   request, wait_until_async)
from tests.contract.sync._support import deadline_sanity

PARENT = identity(101)
A, B = identity(201), identity(202)


class NormalHandlerTest(RequestsAsyncContractCase):
    async def test_handler_result_and_forwarded_count(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        seen = []

        async def handler(req, source):
            seen.append((req.kind, req.payload, source))
            return {'echo': req.payload}
        kernel.channels.register_request_handler('test.echo', handler)
        req = request('test.echo', payload=[1, 2], initiator=PARENT)
        up.send_object(req)
        unit = await up.next_unit_async(lambda u: is_reply(u, req.request_id))
        self.assertIsNotNone(unit)
        answer = unit.value
        self.assertEqual((answer.world, answer.initiator, answer.forwarded), (kernel.channels.world_identity, PARENT, 2))
        self.assertEqual((answer.result, answer.error), ({'echo': [1, 2]}, None))
        self.assertEqual(seen, [('test.echo', [1, 2], 'uplink')])
        for peer in (peer_a, peer_b):
            forwarded = await peer.next_unit_async(lambda u: is_request(u, 'test.echo'))
            self.assertEqual(forwarded.value.request_id, req.request_id, 'переслан вниз тем же номером')
        self.assertFalse([u for u in await up.units_async() if is_request(u)], 'источнику не возвращается')
        self.assert_no_warnings(kernel)

    async def test_failed_handler_replies_error_and_warns(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)

        async def handler(req, source):
            raise ValueError('плохо')
        kernel.channels.register_request_handler('test.fail', handler)
        req = request('test.fail', initiator=PARENT)
        up.send_object(req)
        answer = (await up.next_unit_async(lambda u: is_reply(u, req.request_id))).value
        self.assertIsNone(answer.result)
        self.assertEqual(answer.error, 'ValueError: плохо')
        self.assertTrue(self.notifications(kernel, 'channels.request_handler_failed', 'WARNING'))

    async def test_unknown_kind_replies_error_and_warns(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        req = request('test.nobody', initiator=PARENT)
        up.send_object(req)
        answer = (await up.next_unit_async(lambda u: is_reply(u, req.request_id))).value
        self.assertTrue(answer.error.startswith('UnknownRequestError'), answer.error)
        self.assertTrue(self.notifications(kernel, 'channels.unknown_request', 'WARNING'))

    async def test_handler_over_deadline_replies_deadline_error(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        gate = AsyncManualResetEvent('gate')

        async def handler(req, source):
            await gate.wait(deadline_sanity(), 0.01)
            return 'late'
        kernel.channels.register_request_handler('test.slow', handler)
        req = request('test.slow', initiator=PARENT, deadline=SHORT)
        up.send_object(req)
        answer = (await up.next_unit_async(lambda u: is_reply(u, req.request_id))).value
        self.assertTrue(answer.error.startswith('RequestDeadlineError'), answer.error)
        gate.set()

    async def test_reply_false_runs_handler_silently(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        ran = []

        async def handler(req, source):
            ran.append(req.payload)
            return 'ignored'
        kernel.channels.register_request_handler('test.fire', handler)
        up.send_object(request('test.fire', payload='x', initiator=PARENT, reply=False))
        self.assertTrue(await wait_until_async(lambda: ran == ['x']))
        self.assertFalse([u for u in await up.units_async() if is_reply(u)], 'ответа нет — не ждут')

    async def test_duplicate_registration_is_refused(self):
        kernel, _ = self.make_requests_kernel()

        async def handler(req, source):
            return None
        kernel.channels.register_request_handler('test.once', handler)
        with self.assertRaises(ValueError):
            kernel.channels.register_request_handler('test.once', handler)


class ThreadedHandlerTest(RequestsAsyncContractCase):
    async def test_deferred_responder_replies_from_another_thread_and_relays_itself(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        kept = []

        def handler(req, source, responder):
            kept.append((req, source, responder))
        kernel.channels.register_request_handler('test.threaded', handler, threaded=True)
        req = request('test.threaded', initiator=PARENT)
        up.send_object(req)
        self.assertTrue(await wait_until_async(lambda: len(kept) == 1))
        _req, source, responder = kept[0]
        self.assertEqual(source, 'uplink')
        self.assertFalse([u for u in await peer_a.units_async(0.1) if is_request(u)], 'пересылку делает обработчик')

        def later():
            count = responder.relay(kernel.channels.world_channels(except_channel='uplink'))
            responder.reply(result={'relayed': count}, forwarded=count)
        spawn_thread(later, sanity=deadline_sanity(), name='later')
        answer = (await up.next_unit_async(lambda u: is_reply(u, req.request_id))).value
        self.assertEqual((answer.result, answer.forwarded), ({'relayed': 2}, 2))
        for peer in (peer_a, peer_b):
            self.assertIsNotNone(await peer.next_unit_async(lambda u: is_request(u, 'test.threaded')))

    async def test_threaded_handler_exception_is_error_reply(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)

        def handler(req, source, responder):
            raise RuntimeError('в потоке')
        kernel.channels.register_request_handler('test.boom', handler, threaded=True)
        req = request('test.boom', initiator=PARENT)
        up.send_object(req)
        answer = (await up.next_unit_async(lambda u: is_reply(u, req.request_id))).value
        self.assertEqual(answer.error, 'RuntimeError: в потоке')
        self.assertTrue(self.notifications(kernel, 'channels.request_handler_failed', 'WARNING'))


class WorldScopeReceiverTest(RequestsAsyncContractCase):
    async def test_world_request_to_me_is_executed_and_answered_up(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        _a, peer_a = self.world(kernel, 'a')

        async def handler(req, source):
            return 'mine'
        kernel.channels.register_request_handler('test.me', handler)
        req = request('test.me', scope=SCOPE_WORLD, target=kernel.channels.world_identity, initiator=PARENT)
        up.send_object(req)
        answer = (await up.next_unit_async(lambda u: is_reply(u, req.request_id))).value
        self.assertEqual((answer.result, answer.forwarded), ('mine', 0))
        self.assertFalse([u for u in await peer_a.units_async() if is_request(u)], 'адресное мне вниз не идёт')

    async def test_world_request_to_my_subtree_is_forwarded_down_only(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        peer_a.send_object(report(A))
        self.assertTrue(await wait_until_async(lambda: kernel.channels.route(A) is _a))
        req = request('test.read', scope=SCOPE_WORLD, target=A, initiator=PARENT)
        up.send_object(req)
        self.assertIsNotNone(await peer_a.next_unit_async(lambda u: is_request(u, 'test.read')))
        self.assertFalse([u for u in await peer_b.units_async() if is_request(u)])
        peer_a.send_object(reply_to(req, A, result='from-a'))
        answer = (await up.next_unit_async(lambda u: is_reply(u, req.request_id))).value
        self.assertEqual((answer.world, answer.result), (A, 'from-a'))

    async def test_world_request_from_below_to_unknown_goes_up(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        _a, peer_a = self.world(kernel, 'a')
        peer_a.send_object(report(A))
        self.assertTrue(await wait_until_async(lambda: kernel.channels.route(A) is _a), 'ребёнок доложился')
        req = request('test.read', scope=SCOPE_WORLD, target=identity(999), initiator=A)
        peer_a.send_object(req)
        self.assertIsNotNone(await up.next_unit_async(lambda u: is_request(u, 'test.read')), 'не моё и не в поддереве — вверх')
        up.send_object(reply_to(req, identity(999), result='above'))
        answer = (await peer_a.next_unit_async(lambda u: is_reply(u, req.request_id))).value
        self.assertEqual(answer.result, 'above')

    async def test_world_request_from_above_to_unknown_is_no_route(self):
        kernel, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        req = request('test.read', scope=SCOPE_WORLD, target=identity(999), initiator=PARENT)
        up.send_object(req)
        answer = (await up.next_unit_async(lambda u: is_reply(u, req.request_id))).value
        self.assertTrue(answer.error.startswith('NoRouteError'), answer.error)

    async def test_reply_for_initiator_in_sibling_subtree_is_routed_by_table(self):
        kernel, _ = self.make_requests_kernel()
        _a, peer_a = self.world(kernel, 'a')
        _b, peer_b = self.world(kernel, 'b')
        peer_b.send_object(report(B))
        self.assertTrue(await wait_until_async(lambda: kernel.channels.route(B) is _b))
        req = request('test.read', scope=SCOPE_WORLD, target=A, initiator=B)
        answer = reply_to(req, A, result='for-b')
        peer_a.send_object(answer)
        got = (await peer_b.next_unit_async(lambda u: is_reply(u, req.request_id))).value
        self.assertEqual((got.world, got.result), (A, 'for-b'))

    async def test_unroutable_reply_is_dropped_with_info(self):
        kernel, _ = self.make_requests_kernel()
        _a, peer_a = self.world(kernel, 'a')
        req = request('test.read', scope=SCOPE_WORLD, target=A, initiator=identity(777))
        peer_a.send_object(reply_to(req, A, result='nowhere'))
        self.assertTrue(await wait_until_async(lambda: self.notifications(kernel, 'channels.reply_unroutable')))
        self.assert_no_warnings(kernel)
