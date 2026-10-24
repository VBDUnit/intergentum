# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд веб-сокетов модуля `net` (ТЗ модуля net §6.5 «Веб-сокеты», §8): `net` ↔ `net` — эхо текста и двоичных,
закрытие с кодом; сырой клиент оснастки — фрагменты, `ping` → `pong`, сообщение сверх потолка → 1009, кадр без маски
→ 1002; `wss` к слушателю с TLS; `upgrade_ws` на обычный запрос — отказ; `close` будит висящий `recv.next`; сторож
утечек; паспорта."""
import asyncio
import base64
import os

from kernel.acts.errors import ActRefusedValueError
from tests.stand.net._support import TLS_CERT, TLS_KEY, Client, NetStandCase, as_module

DEADLINE = 10.0
ACTS = ('net.ws.connect', 'net.http_server.upgrade_ws', 'net.ws.recv.begin', 'net.ws.recv.next',
        'net.ws.recv.finish', 'net.ws.send', 'net.ws.close')


def frame(opcode, payload, *, fin=True, mask=True):
    """Кадр сырого клиента (RFC 6455 §5.2) — оснастка независимо от либы модуля."""
    head = bytes(((0x80 if fin else 0) | opcode,))
    size = len(payload)
    bit = 0x80 if mask else 0
    if size < 126:
        head += bytes((bit | size,))
    elif size < 65536:
        head += bytes((bit | 126,)) + size.to_bytes(2, 'big')
    else:
        head += bytes((bit | 127,)) + size.to_bytes(8, 'big')
    if not mask:
        return head + payload
    key = os.urandom(4)
    return head + key + bytes(byte ^ key[index % 4] for index, byte in enumerate(payload))


async def read_frame(reader):
    """Кадр сервера (без маски) → `(опкод, полезная нагрузка)`."""
    first, second = await asyncio.wait_for(reader.readexactly(2), DEADLINE)
    size = second & 0x7F
    if size == 126:
        size = int.from_bytes(await reader.readexactly(2), 'big')
    elif size == 127:
        size = int.from_bytes(await reader.readexactly(8), 'big')
    return first & 0x0F, await asyncio.wait_for(reader.readexactly(size), DEADLINE)


class WsStandCase(NetStandCase):
    async def ws_server(self, listener, on_socket=None):
        """Потребитель-сервер: `/ws` — `upgrade_ws` и эхо до конца; итог каждого веб-сокета — в `self.ended`."""
        self.ended = []

        async def echo(ws):
            iterator = await self.act('net.ws.recv.begin', ws)
            while True:
                message = await self.act('net.ws.recv.next', iterator)
                if message['done']:
                    self.ended.append(message)
                    return
                await self.act('net.ws.send', ws, message['data'], message['kind'])

        async def handler(item):
            if item['path'] != '/ws':
                with self.assertRaises(ActRefusedValueError):
                    await self.act('net.http_server.upgrade_ws', item['session'])
                await self.send(item['session'], 404, None, b'no')
                return
            ws = await self.act('net.http_server.upgrade_ws', item['session'], {'X-Server': 'net'})
            asyncio.get_running_loop().create_task(on_socket(ws) if on_socket else echo(ws))
        return await self.serve(listener, handler)

    async def raw_client(self, path='/ws'):
        reader, writer = await asyncio.wait_for(asyncio.open_connection('127.0.0.1', self.port), DEADLINE)
        key = base64.b64encode(os.urandom(16)).decode()
        writer.write(f'GET {path} HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
                     f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n'.encode())
        head = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), DEADLINE)
        self.assertTrue(head.startswith(b'HTTP/1.1 101 '), head)
        self.assertIn(b'X-Server: net', head)
        return reader, writer


class EchoTest(WsStandCase):
    async def test_net_to_net_text_binary_and_close(self):
        listener = await self.listen()
        task = await self.ws_server(listener)
        ws = await self.act('net.ws.connect', f'ws://127.0.0.1:{self.port}/ws', {'X-Client': '1'})
        iterator = await self.act('net.ws.recv.begin', ws)
        await self.act('net.ws.send', ws, 'привет')
        self.assertEqual(await self.act('net.ws.recv.next', iterator),
                         {'kind': 'text', 'data': 'привет', 'done': False})
        blob = os.urandom(200 * 1024)
        await self.act('net.ws.send', ws, blob, 'binary')
        self.assertEqual((await self.act('net.ws.recv.next', iterator))['data'], blob)
        await self.act('net.ws.close', ws, 4000, 'bye')
        self.assertTrue(await self.wait_for(lambda: self.ended), 'сервер увидел закрытие')
        self.assertEqual((self.ended[0]['code'], self.ended[0]['reason']), (4000, 'bye'))
        task.cancel()
        self.assert_no_warnings(self.kernel)

    async def test_plain_request_is_not_upgraded(self):
        listener = await self.listen()
        task = await self.ws_server(listener)
        client = await Client.connect(self.port)
        await client.send(b'GET /plain HTTP/1.1\r\nHost: x\r\n\r\n')
        self.assertEqual((await client.response())[0], 404)
        client.close()
        task.cancel()

    async def test_wss_to_a_tls_listener(self):
        os.environ['SSL_CERT_FILE'] = TLS_CERT                # доверять паре стенда
        self.addCleanup(os.environ.pop, 'SSL_CERT_FILE', None)
        listener = await self.listen(None, TLS_CERT, TLS_KEY)
        task = await self.ws_server(listener)
        ws = await self.act('net.ws.connect', f'wss://localhost:{self.port}/ws')
        iterator = await self.act('net.ws.recv.begin', ws)
        await self.act('net.ws.send', ws, 'secure')
        self.assertEqual((await self.act('net.ws.recv.next', iterator))['data'], 'secure')
        await self.act('net.ws.close', ws)
        task.cancel()


class RawClientTest(WsStandCase):
    async def test_fragments_and_ping(self):
        listener = await self.listen()
        task = await self.ws_server(listener)
        reader, writer = await self.raw_client()
        writer.write(frame(0x1, 'при'.encode(), fin=False) + frame(0x9, b'are you there') +
                     frame(0x0, 'вет'.encode()))
        await writer.drain()
        self.assertEqual(await read_frame(reader), (0xA, b'are you there'), 'ping — pong сразу, посреди сообщения')
        self.assertEqual(await read_frame(reader), (0x1, 'привет'.encode()), 'фрагменты собраны')
        writer.write(frame(0x8, (1000).to_bytes(2, 'big')))
        await writer.drain()
        self.assertEqual(await read_frame(reader), (0x8, (1000).to_bytes(2, 'big')), 'ответный кадр закрытия')
        self.assertTrue(await self.wait_for(lambda: self.ended))
        writer.close()
        task.cancel()

    async def test_unmasked_client_frame_is_a_protocol_error(self):
        listener = await self.listen()
        task = await self.ws_server(listener)
        reader, writer = await self.raw_client()
        writer.write(frame(0x1, b'naked', mask=False))
        await writer.drain()
        opcode, payload = await read_frame(reader)
        self.assertEqual((opcode, int.from_bytes(payload[:2], 'big')), (0x8, 1002))
        self.assertTrue(await self.wait_for(lambda: self.ended))
        self.assertEqual(self.ended[0]['code'], 1002)
        writer.close()
        task.cancel()


class CapTest(WsStandCase):
    OVERRIDES = {('limits', 'max_ws_message_mb'): 1}

    async def test_message_over_the_cap_closes_with_1009(self):
        listener = await self.listen()
        task = await self.ws_server(listener)
        reader, writer = await self.raw_client()
        writer.write(frame(0x2, b'x' * (1024 * 1024 + 1)))
        await writer.drain()
        opcode, payload = await read_frame(reader)
        self.assertEqual((opcode, int.from_bytes(payload[:2], 'big')), (0x8, 1009))
        self.assertTrue(await self.wait_for(lambda: self.ended))
        self.assertEqual(self.ended[0]['code'], 1009)
        writer.close()
        task.cancel()


class LifecycleTest(WsStandCase):
    async def test_close_wakes_a_hanging_recv(self):
        listener = await self.listen()
        held = []

        async def keep(ws):
            held.append(ws)
        task = await self.ws_server(listener, keep)
        ws = await self.act('net.ws.connect', f'ws://127.0.0.1:{self.port}/ws')
        iterator = await self.act('net.ws.recv.begin', ws)
        hanging = asyncio.get_running_loop().create_task(self.act('net.ws.recv.next', iterator))
        await asyncio.sleep(0.2)
        await self.act('net.ws.close', ws)
        with self.assertRaises(ConnectionAbortedError):
            await asyncio.wait_for(hanging, DEADLINE)
        task.cancel()

    async def test_websocket_dies_with_the_tool_that_opened_it(self):
        listener = await self.listen()
        task = await self.ws_server(listener)
        url = f'ws://127.0.0.1:{self.port}/ws'

        async def opener():
            await self.kernel.acts.kernel_get_act_atomic('net.ws.connect').run_async(url)
            return 'opened'

        self.register(self.kernel, 'opener', opener, external=True)
        await self.run_tool(self.kernel, self.root, 'opener')
        self.assertTrue(await self.wait_for(lambda: self.ended), 'тул умер — веб-сокет закрыт, сервер увидел конец')
        task.cancel()

    async def test_passports(self):
        with as_module('consumer'):
            acts = {name: self.kernel.acts.kernel_get_act_atomic(name) for name in ACTS}
        for name, act in acts.items():
            self.assertEqual((act.sync, act.categories), ('async', ('network', 'external')), name)
        self.assertEqual(acts['net.ws.connect'].kind, 'wrapped')
        for name in ('net.ws.connect', 'net.http_server.upgrade_ws'):
            self.assertEqual({a.name for a in acts[name].arguments if a.secret}, {'headers'}, name)
