# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд HTTP-сервера модуля `net` (ТЗ модуля net §6.5 — контракт с gui; §8): загрузка и выгрузка; запрос-ответ и
keep-alive (сессия = один запрос); тело запроса порциями и давление; потоковый ответ; ответ раньше конца тела;
коды, которые `net` отвечает сам; 100-continue; клиент ушёл; закрытие слушателя; потолок соединений; срок молчания
клиента; занятый порт; сторож утечек; тишина."""
import asyncio
import importlib
from unittest.mock import patch

from kernel.acts.errors import ActRefusedValueError, TalonError
from kernel.modules import STATE_LOADED
from tests.stand.net._support import MODULE, Client, NetStandCase, as_module, free_port, port_is_free

ACTS = ('net.http_server.listen', 'net.http_server.accept.begin', 'net.http_server.accept.next',
        'net.http_server.accept.finish', 'net.http_server.send', 'net.http_server.close')


def get(path='/', extra=b''):
    return b'GET ' + path.encode() + b' HTTP/1.1\r\nHost: x\r\n' + extra + b'\r\n'


class LifecycleTest(NetStandCase):
    async def test_loaded_with_public_acts(self):
        info = self.kernel.modules.kernel_get_module_info_atomic(MODULE)
        self.assertEqual((info.state, info.critical), (STATE_LOADED, True))
        with as_module('consumer'):
            for name in ACTS:
                self.assertTrue(self.kernel.acts.kernel_act_exists_atomic(name), name)
            self.assertFalse(self.kernel.acts.kernel_act_exists_atomic('net.resources.release'), 'приватный')
        self.assert_no_warnings(self.kernel)

    async def test_unload_leaves_nothing_and_closes_listeners(self):
        await self.listen()
        self.assertFalse(port_is_free(self.port))
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.journal_gap'), ())
        self.assertTrue(await self.wait_for(lambda: port_is_free(self.port)), 'слушатель закрыт подготовкой к выгрузке')


class RequestResponseTest(NetStandCase):
    async def test_request_and_keep_alive_sessions(self):
        listener = await self.listen()
        seen = []

        async def handler(item):
            seen.append(item)
            await self.send(item['session'], 200, {'Content-Type': 'text/plain'}, f'hello {item["path"]}'.encode())

        task = await self.serve(listener, handler)
        client = await Client.connect(self.port)
        await client.send(get('/a?x=1', b'X-Token: secret\r\n'))
        status, headers, body = await client.response()
        self.assertEqual((status, body, headers['content-length']), (200, b'hello /a?x=1', '12'))
        await client.send(get('/b'))
        status, _headers, body = await client.response()
        self.assertEqual((status, body), (200, b'hello /b'))
        first, second = seen
        self.assertNotEqual(first['session'], second['session'], 'сессия = один запрос')
        self.assertEqual((first['method'], first['path'], first['headers']['x-token'], first['more'], first['body']),
                         ('GET', '/a?x=1', 'secret', False, b''))
        self.assertEqual(first['client']['address'], '127.0.0.1')
        client.close()
        task.cancel()
        self.assert_no_warnings(self.kernel)

    async def test_send_into_finished_session_is_a_talon_error(self):
        listener = await self.listen()
        sessions = []

        async def handler(item):
            sessions.append(item['session'])
            await self.send(item['session'], 204)

        task = await self.serve(listener, handler)
        client = await Client.connect(self.port)
        await client.send(get())
        status, headers = await client.head()
        self.assertEqual(status, 204)
        self.assertNotIn('content-length', headers)
        with self.assertRaises(TalonError):
            await self.send(sessions[0], None, None, b'late')
        client.close()
        task.cancel()

    async def test_streaming_response_is_chunked(self):
        listener = await self.listen()

        async def handler(item):
            for index in range(3):
                await self.send(item['session'], 200 if index == 0 else None, None, f'part{index};'.encode(), True)
            await self.send(item['session'], None, None, b'end', False)

        task = await self.serve(listener, handler)
        client = await Client.connect(self.port)
        await client.send(get())
        status, headers, body = await client.response()
        self.assertEqual((status, headers['transfer-encoding'], body), (200, 'chunked', b'part0;part1;part2;end'))
        client.close()
        task.cancel()

    async def test_reserved_headers_are_refused(self):
        listener = await self.listen()
        errors = []

        async def handler(item):
            try:
                await self.send(item['session'], 200, {'Transfer-Encoding': 'gzip'}, b'x')
            except ActRefusedValueError as error:
                errors.append(error)
                await self.send(item['session'], 200, None, b'ok')

        task = await self.serve(listener, handler)
        client = await Client.connect(self.port)
        await client.send(get())
        self.assertEqual((await client.response())[2], b'ok')
        self.assertEqual(len(errors), 1)
        client.close()
        task.cancel()


class RequestBodyTest(NetStandCase):
    async def test_body_comes_in_portions_with_back_pressure(self):
        listener = await self.listen()
        payload = bytes(range(256)) * 1200                      # 300 КБ — несколько порций по 64 КБ
        got = []

        async def handler(item):
            got.append(item)
            if not item['more']:
                await self.send(item['session'], 200, None, str(sum(len(i['body']) for i in got)).encode())

        task = await self.serve(listener, handler)
        client = await Client.connect(self.port)
        await client.send(b'POST /up HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n\r\n' % len(payload) + payload)
        status, _headers, body = await client.response()
        self.assertEqual((status, int(body)), (200, len(payload)))
        self.assertGreater(len(got), 2)
        self.assertEqual(b''.join(item['body'] for item in got), payload)
        self.assertEqual({item['session'] for item in got}, {got[0]['session']}, 'порции — с тем же талоном')
        self.assertEqual([item['more'] for item in got], [True] * (len(got) - 1) + [False])
        client.close()
        task.cancel()

    async def test_chunked_request_body(self):
        listener = await self.listen()
        got = []

        async def handler(item):
            got.append(item['body'])
            if not item['more']:
                await self.send(item['session'], 200, None, b''.join(got))

        task = await self.serve(listener, handler)
        client = await Client.connect(self.port)
        await client.send(b'POST / HTTP/1.1\r\nHost: x\r\nTransfer-Encoding: chunked\r\n\r\n'
                          b'5\r\nhello\r\n1;ext=1\r\n \r\n5\r\nworld\r\n0\r\nX-T: 1\r\n\r\n')
        self.assertEqual((await client.response())[2], b'hello world')
        client.close()
        task.cancel()

    async def test_early_answer_closes_the_connection(self):
        listener = await self.listen()

        async def handler(item):
            await self.send(item['session'], 413, None, b'too big')

        task = await self.serve(listener, handler)
        client = await Client.connect(self.port)
        await client.send(b'POST / HTTP/1.1\r\nHost: x\r\nContent-Length: 1000000\r\n\r\n' + b'x' * 1000)
        status, headers, body = await client.response()
        self.assertEqual((status, headers.get('connection'), body), (413, 'close', b'too big'))
        self.assertTrue(await client.closed())
        client.close()
        task.cancel()

    async def test_expect_100_continue(self):
        listener = await self.listen()
        got = []

        async def handler(item):
            got.append(item)
            if not item['more']:
                await self.send(item['session'], 200, None, b''.join(i['body'] for i in got))

        task = await self.serve(listener, handler)
        client = await Client.connect(self.port)
        await client.send(b'POST / HTTP/1.1\r\nHost: x\r\nContent-Length: 4\r\nExpect: 100-continue\r\n\r\n')
        status, _headers = await client.head()
        self.assertEqual(status, 100, 'net просит тело сам, когда потребитель его берёт')
        await client.send(b'data')
        status, _headers, body = await client.response()
        self.assertEqual((status, body), (200, b'data'))
        client.close()
        task.cancel()


class SelfAnswersTest(NetStandCase):
    async def test_codes_net_answers_itself(self):
        listener = await self.listen()
        delivered = []

        async def handler(item):
            delivered.append(item['path'])
            await self.send(item['session'], 200, None, b'ok')

        task = await self.serve(listener, handler)
        cases = (
            (b'GET /' + b'a' * 9000 + b' HTTP/1.1\r\nHost: x\r\n\r\n', 414),
            (b'GET / HTTP/1.1\r\nHost: x\r\n' + b'X-Big: ' + b'b' * 70000 + b'\r\n\r\n', 431),
            (b'GET / HTTP/1.1\r\n bad-fold\r\n\r\n', 400),
            (b'POST / HTTP/1.1\r\nTransfer-Encoding: gzip\r\n\r\n', 501),
            (b'GET / HTTP/2.0\r\n\r\n', 505),
            (b'POST / HTTP/1.1\r\nContent-Length: 3\r\nTransfer-Encoding: chunked\r\n\r\n', 400),
        )
        for raw, code in cases:
            with self.subTest(code=code):
                client = await Client.connect(self.port)
                await client.send(raw)
                status, headers = await client.head()
                self.assertEqual((status, headers.get('connection')), (code, 'close'))
                client.close()
        client = await Client.connect(self.port)
        await client.send(get('/after'))
        await client.response()
        self.assertEqual(delivered, ['/after'], 'отвергнутые запросы потребителю не доходят')
        client.close()
        task.cancel()


class FailuresTest(NetStandCase):
    async def test_client_gone_is_a_connection_error(self):
        listener = await self.listen()
        failures = []
        arrived = asyncio.Event()

        async def handler(item):
            await self.send(item['session'], 200, None, b'first', True)
            arrived.set()
            for _ in range(200):
                await asyncio.sleep(0.05)
                try:
                    await self.send(item['session'], None, None, b'more', True)
                except ConnectionError as error:
                    failures.append(error)
                    return

        task = await self.serve(listener, handler)
        client = await Client.connect(self.port)
        await client.send(get())
        await client.head()
        await asyncio.wait_for(arrived.wait(), 10)
        client.writer.transport.abort()
        self.assertTrue(await self.wait_for(lambda: failures), 'send в ушедшего клиента — ConnectionError')
        task.cancel()

    async def test_closing_listener_ends_the_iterator(self):
        listener = await self.listen()
        iterator = await self.act('net.http_server.accept.begin', listener)
        waiting = asyncio.get_running_loop().create_task(self.act('net.http_server.accept.next', iterator))
        await asyncio.sleep(0.2)
        await self.act('net.http_server.close', listener)
        self.assertEqual(await asyncio.wait_for(waiting, 10), {'done': True})
        self.assertTrue(await self.wait_for(lambda: port_is_free(self.port)))

    async def test_busy_port_is_an_os_error_and_an_operator_notice(self):
        await self.listen()
        with self.assertRaises(OSError):
            await self.listen()
        self.assertEqual(len(self.notifications(self.kernel, code='net.port_bind_failed')), 1)

    async def test_wrong_arguments_are_refused(self):
        with self.assertRaises(ActRefusedValueError):
            await self.act('net.http_server.listen', 70000)
        with self.assertRaises(ActRefusedValueError):
            await self.act('net.http_server.listen', free_port(), None, 'cert.pem')

    async def test_connection_cap_answers_503(self):
        listener = await self.listen(None, None, None, 1)
        clients = []

        async def handler(item):
            await self.send(item['session'], 200, None, b'ok')

        task = await self.serve(listener, handler)
        first = await Client.connect(self.port)
        await first.send(get())
        await first.response()
        second = await Client.connect(self.port)
        status, _headers = await second.head()
        self.assertEqual(status, 503)
        clients.append(second)
        first.close()                                            # место освободилось: следующий запрос дойдёт
        await self.send_probe_for_notice(listener)
        self.assertEqual(len(self.notifications(self.kernel, code='net.connection_limit')), 1)
        for client in clients:
            client.close()
        task.cancel()

    async def send_probe_for_notice(self, listener):
        """Оповещение о потолке выпускает обёртка `accept.next` — нужен ещё один элемент очереди."""
        third = None
        for _ in range(50):
            await asyncio.sleep(0.05)
            third = await Client.connect(self.port)
            await third.send(get())
            try:
                await third.response()
                break
            except (asyncio.IncompleteReadError, ConnectionError):
                third.close()
                third = None
        if third is not None:
            third.close()

    async def test_silent_client_is_closed_by_the_inbound_deadline(self):
        await self.listen(None, None, None, None, None, 1)
        client = await Client.connect(self.port)
        await client.send(b'GET / HTTP/1.1\r\n')                 # голова не дописана — клиент молчит
        self.assertTrue(await client.closed())
        client.close()


class LeakGuardTest(NetStandCase):
    async def test_late_listen_after_execution_cleanup(self):
        bodies = importlib.import_module('modules.net.acts.server.bodies')
        owners = importlib.import_module('modules.net.handlers.owners')
        enter, allow, cleaned = asyncio.Event(), asyncio.Event(), asyncio.Event()
        binding = bodies.run_blocking
        cleanup = owners.release_execution
        opening = []

        async def hold_bind(fn, *args, **kwargs):
            if fn is bodies.bind_socket:
                enter.set()
                await allow.wait()
            return await binding(fn, *args, **kwargs)

        async def observe_cleanup(number):
            await cleanup(number)
            cleaned.set()

        async def opener():
            act = self.kernel.acts.kernel_get_act_atomic('net.http_server.listen')
            opening.append(asyncio.create_task(act.run_async(self.port)))
            await enter.wait()
            return 'started'

        with patch.object(bodies, 'run_blocking', hold_bind), patch.object(owners, 'release_execution', observe_cleanup):
            self.register(self.kernel, 'opener', opener, external=True)
            async with asyncio.timeout(10):
                try:
                    await self.run_tool(self.kernel, self.root, 'opener')
                    await cleaned.wait()
                finally:
                    allow.set()
                await opening[0]
            self.assertTrue(port_is_free(self.port))
            self.assert_no_warnings(self.kernel)

    async def test_listener_dies_with_the_tool_that_opened_it(self):
        port = self.port

        async def opener():
            await self.kernel.acts.kernel_get_act_atomic('net.http_server.listen').run_async(port)
            return 'opened'

        self.register(self.kernel, 'opener', opener, external=True)
        await self.run_tool(self.kernel, self.root, 'opener')
        self.assertTrue(await self.wait_for(lambda: port_is_free(port)), 'тул умер — его слушатель закрыт')
        self.assertTrue(await self.wait_for(lambda: self.notifications(self.kernel, code='net.resources_released')))
        self.assert_no_warnings(self.kernel)
