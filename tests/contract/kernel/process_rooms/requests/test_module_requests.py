# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Слой запросов для модулей (заход К-4 ТЗ 2.6, приложение 06b §2.4): модуль регистрирует обработчик вида запроса со
своим префиксом и шлёт запрос любому модулю другого мира; ответы — как у ядра; обработчик идёт под кадром модуля;
мир без обработчика отвечает ошибкой; выгрузка снимает обработчик; дверь со скоупом актов.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio

from kernel.action_context import current_module
from kernel.acts.errors import ActNotAllowedError
from kernel.acts.scope import allowed_acts_scope
from kernel.channels.errors import ReplyError, RequestError, RequestHandlerError
from kernel.channels.kinds import SCOPE_ROOT, SCOPE_TREE, SCOPE_WORLD
from kernel.channels.requests import RequestOutcome
from kernel.notifications import SEVERITY_INFO
from tests.contract.kernel.process_rooms.requests._support import (PROTOCOL_NATIVE, RequestsAsyncContractCase, as_module, identity,
                                                                   is_reply, is_request, reply_to, report, request)

A = identity(201)


async def echo_handler(req):
    return {'echo': req.payload, 'kind': req.kind}


async def failing_handler(req):
    raise ValueError('обработчик модуля упал намеренно')


class ModuleRequestHandlersTest(RequestsAsyncContractCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.kernel, _ = self.make_requests_kernel()
        self.channels = self.kernel.channels

    def test_registration_requires_the_own_prefix_and_refuses_repeats(self):
        with as_module('alpha'):
            self.assertEqual(self.channels.kernel_register_request_handler_atomic('alpha.echo', echo_handler), 'alpha.echo')
            with self.assertRaises(RequestHandlerError) as caught:
                self.channels.kernel_register_request_handler_atomic('beta.echo', echo_handler)
            self.assertIn('beta', str(caught.exception))
            with self.assertRaises(RequestHandlerError):
                self.channels.kernel_register_request_handler_atomic('alpha.echo', echo_handler)
            with self.assertRaises(RequestHandlerError):
                self.channels.kernel_register_request_handler_atomic('alpha', echo_handler)
            with self.assertRaises(RequestHandlerError):
                self.channels.kernel_register_request_handler_atomic('alpha.sync', lambda req: None)
        with as_module('beta'):
            with self.assertRaises(RequestHandlerError):
                self.channels.kernel_unregister_request_handler_atomic('alpha.echo')
        with as_module('alpha'):
            self.assertTrue(self.channels.kernel_unregister_request_handler_atomic('alpha.echo'))
            self.assertFalse(self.channels.kernel_unregister_request_handler_atomic('alpha.echo'))

    async def test_request_from_a_neighbour_is_answered_by_the_module_handler_under_its_frame(self):
        frames = []

        async def noting(req):
            frames.append(current_module())
            self.kernel.notifications.kernel_notify_atomic(SEVERITY_INFO, 'alpha.handled', 'ok')
            return 'answered'
        with as_module('alpha'):
            self.channels.kernel_register_request_handler_atomic('alpha.ask', noting)
        _a, peer_a = self.world(self.kernel, 'a')
        req = request('alpha.ask', scope=SCOPE_WORLD, target=self.channels.world_identity, initiator=A, payload=5)
        peer_a.send_object(req)
        unit = await peer_a.next_unit_async(lambda unit: is_reply(unit, req.request_id))
        self.assertIsNotNone(unit)
        self.assertEqual((unit.value.result, unit.value.error), ('answered', None))
        self.assertEqual(frames, ['alpha'], 'обработчик идёт под кадром функции модуля-владельца')
        notes = [n for n in self.kernel.notifications.ring_snapshot() if n.code == 'alpha.handled']
        self.assertEqual([n.source for n in notes], ['alpha'])
        self.assert_no_warnings(self.kernel)

    async def test_missing_handler_and_failing_handler_answer_with_an_error(self):
        _a, peer_a = self.world(self.kernel, 'a')
        req = request('gamma.none', scope=SCOPE_WORLD, target=self.channels.world_identity, initiator=A)
        peer_a.send_object(req)
        unit = await peer_a.next_unit_async(lambda unit: is_reply(unit, req.request_id))
        self.assertIsNotNone(unit.value.error)
        self.assertIn('gamma.none', unit.value.error)
        with as_module('alpha'):
            self.channels.kernel_register_request_handler_atomic('alpha.fail', failing_handler)
        req = request('alpha.fail', scope=SCOPE_WORLD, target=self.channels.world_identity, initiator=A)
        peer_a.send_object(req)
        unit = await peer_a.next_unit_async(lambda unit: is_reply(unit, req.request_id))
        self.assertIn('намеренно', unit.value.error)

    async def test_module_request_goes_out_and_the_outcome_is_by_world(self):
        _a, peer_a = self.world(self.kernel, 'a')
        with as_module('alpha'):
            task = asyncio.ensure_future(self.channels.kernel_request_module_async('beta.ask', {'q': 1}, scope=SCOPE_TREE,
                                                                             deadline=1.0))
        unit = await peer_a.next_unit_async(lambda unit: is_request(unit, 'beta.ask'))
        self.assertIsNotNone(unit)
        peer_a.send_object(reply_to(unit.value, A, result='b-ok'))
        outcome = await task
        self.assertIsInstance(outcome, RequestOutcome)
        self.assertEqual(outcome.replies, {A: 'b-ok'})
        peer_a.send_object(report(A))
        with as_module('alpha'):
            task = asyncio.ensure_future(self.channels.kernel_request_module_async('beta.ask', None, scope=SCOPE_WORLD,
                                                                             target=A, deadline=1.0))
        unit = await peer_a.next_unit_async(lambda unit: is_request(unit, 'beta.ask'))
        peer_a.send_object(reply_to(unit.value, A, error='ValueError: нет'))
        outcome = await task
        self.assertIsInstance(outcome.replies[A], ReplyError)

    async def test_world_request_takes_a_remote_room_id_as_the_address(self):
        """Вердикт 19.10 (отчёт 2.6 ч. II): модуль думает комнатами — адресат охвата `world` может быть id удалённой
        комнаты; ядро переводит его в идентичность мира по каналу комнаты; комната ещё не доложилась — «маршрута нет»."""
        from kernel.channels.errors import NoRouteError
        from kernel.entities.identifiers import RoomId
        room_id = RoomId.generate()
        _a, peer_a = self.world(self.kernel, 'a', room_id=room_id)
        with as_module('alpha'), self.assertRaises(NoRouteError) as caught:
            await self.channels.kernel_request_module_async('beta.ask', None, scope=SCOPE_WORLD, target=room_id, deadline=1.0)
        self.assertIn(room_id.value, str(caught.exception))
        peer_a.send_object(report(A))
        await self.wait_for(lambda: self.channels.route(A) is not None)
        with as_module('alpha'):
            task = asyncio.ensure_future(self.channels.kernel_request_module_async('beta.ask', {'q': 2}, scope=SCOPE_WORLD,
                                                                             target=room_id, deadline=1.0))
        unit = await peer_a.next_unit_async(lambda unit: is_request(unit, 'beta.ask'))
        self.assertEqual(unit.value.target, A, 'на провод уходит идентичность мира, не id комнаты')
        peer_a.send_object(reply_to(unit.value, A, result='b-ok'))
        outcome = await task
        self.assertEqual(outcome.replies, {A: 'b-ok'})
        with as_module('alpha'), self.assertRaises(NoRouteError):
            await self.channels.kernel_request_module_async('beta.ask', None, scope=SCOPE_WORLD, target=RoomId.generate(),
                                                            deadline=1.0)

    async def test_restricted_caller_cannot_request_and_kernel_kinds_are_closed(self):
        channel_a, _peer_a = self.world(self.kernel, 'a')
        with as_module('tool_module'), allowed_acts_scope(()):
            with self.assertRaises(ActNotAllowedError):
                await self.channels.kernel_request_module_async('beta.ask', None, scope=SCOPE_TREE, deadline=1.0)
        self.assertEqual(channel_a.writes_pending(), 0)
        with as_module('alpha'):
            with self.assertRaises(RequestError):
                await self.channels.kernel_request_module_async('world_lock.freeze', None, scope=SCOPE_TREE, deadline=1.0)

    async def test_root_scope_runs_locally_at_the_root(self):
        """Решение владельца 23.10: модулю доступен охват «корень» — головной процесс дерева; у корня запрос
        исполняется обработчиком модуля у себя."""
        with as_module('alpha'):
            self.channels.kernel_register_request_handler_atomic('alpha.head', echo_handler)
            outcome = await self.channels.kernel_request_module_async('alpha.head', 7, scope=SCOPE_ROOT, deadline=1.0)
        self.assertEqual(outcome.replies, {self.channels.world_identity: {'echo': 7, 'kind': 'alpha.head'}})


class ModuleRootScopeFromChildTest(RequestsAsyncContractCase):
    async def test_root_scope_goes_up_from_a_child(self):
        """У ребёнка запрос модуля охватом «корень» уходит вверх, без адресата; ответ корня — в итоге."""
        child, up = self.make_requests_kernel(uplink=PROTOCOL_NATIVE)
        with as_module('alpha'):
            task = asyncio.ensure_future(child.channels.kernel_request_module_async('alpha.head', 8, scope=SCOPE_ROOT,
                                                                                  deadline=1.0))
        unit = await up.next_unit_async(lambda unit: is_request(unit, 'alpha.head'))
        self.assertEqual((unit.value.scope, unit.value.target, unit.value.payload), (SCOPE_ROOT, None, 8))
        up.send_object(reply_to(unit.value, A, result='root-ok'))
        self.assertEqual((await task).replies, {A: 'root-ok'})
