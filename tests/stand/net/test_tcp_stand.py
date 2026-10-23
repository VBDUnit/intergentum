# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд TCP модуля `net` (ТЗ модуля net §6.5 «TCP», §8): эхо `net` ↔ `net` (слушатель и подключение — актами),
чтение порциями и конец передачи, запись с TLS к слушателю `net` HTTP по самоподписанной паре, потолок соединений,
закрытие слушателя будит ждущий `accept.next`, `close` при висящем `read.next`, срок молчания, отказы, сторож утечек,
паспорта, статус."""
import asyncio
import os

from kernel.acts.errors import ActRefusedTypeError, ActRefusedValueError, TalonError
from tests.stand.net._support import TLS_CERT, TLS_KEY, NetStandCase, as_module, free_port, port_is_free

DEADLINE = 10.0
ACTS = ('net.tcp.connect', 'net.tcp.listen', 'net.tcp.accept.begin', 'net.tcp.accept.next', 'net.tcp.accept.finish',
        'net.tcp.read.begin', 'net.tcp.read.next', 'net.tcp.read.finish', 'net.tcp.write', 'net.tcp.close')


class TcpStandCase(NetStandCase):
    async def tcp_listen(self, *args, module='consumer'):
        return await self.act('net.tcp.listen', self.port, *args, module=module)

    async def connect(self, port=None, timeout=None, tls=False, host='127.0.0.1'):
        return await self.act('net.tcp.connect', host, port or self.port, timeout, tls)

    async def read_all(self, connection):
        iterator = await self.act('net.tcp.read.begin', connection)
        out = b''
        while True:
            piece = await self.act('net.tcp.read.next', iterator)
            out += piece['data']
            if piece['done']:
                await self.act('net.tcp.read.finish', iterator)
                return out

    async def echo_server(self, listener):
        """Эхо-потребитель: каждое входящее — читать и писать назад до конца передачи, потом закрыть."""
        iterator = await self.act('net.tcp.accept.begin', listener)

        async def serve(connection):
            reader = await self.act('net.tcp.read.begin', connection)
            while True:
                piece = await self.act('net.tcp.read.next', reader)
                if piece['data']:
                    await self.act('net.tcp.write', connection, piece['data'])
                if piece['done']:
                    break
            await self.act('net.tcp.close', connection)

        async def loop():
            while True:
                item = await self.act('net.tcp.accept.next', iterator)
                if item.get('done'):
                    return
                asyncio.get_running_loop().create_task(serve(item['connection']))
        return asyncio.get_running_loop().create_task(loop())


class EchoTest(TcpStandCase):
    async def test_echo_between_net_and_net(self):
        listener = await self.tcp_listen()
        task = await self.echo_server(listener)
        connection = await self.connect()
        payload = os.urandom(300 * 1024)                       # больше порции чтения — несколько порций
        await self.act('net.tcp.write', connection, payload)
        reader = await self.act('net.tcp.read.begin', connection)
        received = b''
        while len(received) < len(payload):
            piece = await self.act('net.tcp.read.next', reader)
            received += piece['data']
            self.assertFalse(piece['done'])
        self.assertEqual(received, payload)
        await self.act('net.tcp.close', connection)
        with self.assertRaises(TalonError):
            await self.act('net.tcp.write', connection, b'x')
        await self.act('net.tcp.close', listener)
        self.assertEqual(await asyncio.wait_for(task, DEADLINE), None, 'закрытие слушателя — итератору done')
        self.assertTrue(await self.wait_for(lambda: port_is_free(self.port)))
        self.assert_no_warnings(self.kernel)

    async def test_peer_end_of_transmission_is_done(self):
        listener = await self.tcp_listen()
        iterator = await self.act('net.tcp.accept.begin', listener)
        client = await asyncio.wait_for(asyncio.open_connection('127.0.0.1', self.port), DEADLINE)
        item = await self.act('net.tcp.accept.next', iterator)
        self.assertEqual(item['peer']['address'], '127.0.0.1')
        client[1].write(b'hello')
        await client[1].drain()
        client[1].close()
        self.assertEqual(await self.read_all(item['connection']), b'hello')

    async def test_tls_to_a_net_https_listener(self):
        os.environ['SSL_CERT_FILE'] = TLS_CERT                # доверять паре стенда (проверку TLS не отключить)
        self.addCleanup(os.environ.pop, 'SSL_CERT_FILE', None)
        http_listener = await self.listen(None, TLS_CERT, TLS_KEY)

        async def handler(item):
            await self.send(item['session'], 200, {'Content-Type': 'text/plain'}, b'over tls')
        task = await self.serve(http_listener, handler)
        connection = await self.connect(self.port, None, True, host='localhost')
        await self.act('net.tcp.write', connection, b'GET / HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n')
        answer = await self.read_all(connection)
        self.assertTrue(answer.startswith(b'HTTP/1.1 200 OK'))
        self.assertTrue(answer.endswith(b'over tls'))
        task.cancel()


class LimitsTest(TcpStandCase):
    async def test_connection_cap_closes_extra_connections(self):
        listener = await self.tcp_listen(None, 1)
        iterator = await self.act('net.tcp.accept.begin', listener)
        first = await asyncio.wait_for(asyncio.open_connection('127.0.0.1', self.port), DEADLINE)
        await self.act('net.tcp.accept.next', iterator)
        second = await asyncio.wait_for(asyncio.open_connection('127.0.0.1', self.port), DEADLINE)
        self.assertEqual(await asyncio.wait_for(second[0].read(), DEADLINE), b'', 'сверх потолка — закрыто сразу')
        status = await self.act('net.status.read', module='net')
        self.assertEqual(status['listeners'][0]['limit_rejected'], 1)
        for _reader, writer in (first, second):
            writer.close()

    async def test_close_wakes_a_hanging_read_and_silence_is_a_timeout(self):
        listener = await self.tcp_listen()
        iterator = await self.act('net.tcp.accept.begin', listener)
        client = await asyncio.wait_for(asyncio.open_connection('127.0.0.1', self.port), DEADLINE)
        accepted = (await self.act('net.tcp.accept.next', iterator))['connection']
        reader = await self.act('net.tcp.read.begin', accepted)
        hanging = asyncio.get_running_loop().create_task(self.act('net.tcp.read.next', reader))
        await asyncio.sleep(0.2)
        await self.act('net.tcp.close', accepted)
        with self.assertRaises(ConnectionAbortedError):
            await asyncio.wait_for(hanging, DEADLINE)
        client[1].close()
        outgoing = await self.connect(self.port, 0.5)
        silent = await self.act('net.tcp.read.begin', outgoing)
        with self.assertRaises(TimeoutError):
            await self.act('net.tcp.read.next', silent)

    async def test_listener_idle_timeout_argument(self):
        listener = await self.tcp_listen(None, None, 0.5)
        iterator = await self.act('net.tcp.accept.begin', listener)
        client = await asyncio.wait_for(asyncio.open_connection('127.0.0.1', self.port), DEADLINE)
        accepted = (await self.act('net.tcp.accept.next', iterator))['connection']
        reader = await self.act('net.tcp.read.begin', accepted)
        with self.assertRaises(TimeoutError):
            await self.act('net.tcp.read.next', reader)          # клиент молчит дольше срока слушателя
        client[1].close()
        with self.assertRaises(ActRefusedValueError):
            await self.act('net.tcp.listen', free_port(), None, None, -1)

    async def test_refused_and_wrong_arguments(self):
        with self.assertRaises(ConnectionRefusedError):
            await self.connect(free_port())
        for args in (('', 80), ('127.0.0.1', 0), ('127.0.0.1', 80, -1)):
            with self.subTest(args=args):
                with self.assertRaises(ActRefusedValueError):
                    await self.act('net.tcp.connect', *args)
        listener = await self.tcp_listen()
        with self.assertRaises(ActRefusedTypeError):
            await self.act('net.tcp.read.begin', listener)
        with self.assertRaises(OSError):
            await self.tcp_listen()                            # порт уже занят
        self.assertEqual(len(self.notifications(self.kernel, code='net.port_bind_failed')), 1)


class PassportsAndGuardTest(TcpStandCase):
    async def test_passports(self):
        with as_module('consumer'):
            acts = {name: self.kernel.acts.kernel_get_act_atomic(name) for name in ACTS}
        for name, act in acts.items():
            self.assertEqual((act.sync, act.categories), ('async', ('network', 'external')), name)
        self.assertEqual((acts['net.tcp.connect'].kind, acts['net.tcp.listen'].kind), ('wrapped', 'wrapped'))

    async def test_listener_and_connection_die_with_the_tool(self):
        port = self.port
        outer = await self.tcp_listen()
        iterator = await self.act('net.tcp.accept.begin', outer)

        async def opener():
            acts = self.kernel.acts
            await acts.kernel_get_act_atomic('net.tcp.listen').run_async(free_port())
            await acts.kernel_get_act_atomic('net.tcp.connect').run_async('127.0.0.1', port)
            return 'opened'

        self.register(self.kernel, 'opener', opener, external=True)
        await self.run_tool(self.kernel, self.root, 'opener')
        accepted = (await self.act('net.tcp.accept.next', iterator))['connection']
        self.assertEqual(await asyncio.wait_for(self.read_all(accepted), DEADLINE), b'',
                         'тул умер — соединение закрыто')
        self.assertTrue(await self.wait_for(lambda: self.notifications(self.kernel, code='net.resources_released')))
