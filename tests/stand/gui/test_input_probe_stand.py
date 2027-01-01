# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Закрытая проба локального источника. Только вымышленный собеседник на своём порту стенда.

Оснастка — не образец. В рабочий GUI сокеты стенда не переносятся.
"""
import asyncio
import importlib
import os
import socket
from contextlib import suppress
from unittest.mock import patch

from kernel.acts import ASYNC, PRIVATE
from kernel.acts.errors import ActNotRegisteredError
from tests._support.waiting import DEADLINE
from tests.stand.gui._support import GuiStandCase, MODULE, as_module
from tests.stand.gui.probe_input import ACT, probe
from tests.stand.net.test_ws_stand import frame

MARKER = 'never-copy-this-marker'
HELLO = ('{"type":"server.info.notify.M2A","version":"4.7.9","protocol_version":"1.0.5",'
         '"systemId":"' + MARKER + '","name":"' + MARKER + '"}').encode()


class InputProbeTest(GuiStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addAsyncCleanup(self.kernel.kernel_shutdown_async, 0)
        self.module = importlib.import_module('modules.gui.acts.input_probe')
        self.http = importlib.import_module('modules.gui.lib.httpwire')

    async def exchange(self, payload=b'', *, head=None, cancel=False, timeout=False):
        # Подменён только адрес константы в копии модуля стенда. У публичного окна нет параметра адреса.
        connected = asyncio.get_running_loop().create_future()

        def accept(reader, writer):
            connected.set_result((reader, writer))

        server = await asyncio.start_server(accept, '127.0.0.1', 0)
        address = server.sockets[0].getsockname()
        async with server, asyncio.timeout(DEADLINE), asyncio.TaskGroup() as group:
            with patch.object(self.module, 'ADDRESS', address), patch.object(
                    self.module, 'DEADLINE_S', 0.5 if timeout else self.module.DEADLINE_S):
                task = group.create_task(probe(self.kernel))
                reader, writer = await connected
                try:
                    raw = await reader.readuntil(b'\r\n\r\n')
                    req = self.http.parse_request_head(raw[:-4], max_line=2048, max_headers=2048)
                    key = self.http.ws.check_client_request(req.method, req.version, req.headers)
                    self.assertEqual(req.target, '/')
                    self.assertEqual(req.headers['host'], '%s:%d' % address)
                    self.assertEqual(set(req.headers), {'host', 'upgrade', 'connection',
                                                       'sec-websocket-key', 'sec-websocket-version'})
                    if head is None:
                        head = self.http.build_response_head(101, self.http.ws.server_headers(key))
                    writer.write(head + payload)
                    await writer.drain()
                    if cancel:
                        task.cancel()
                        with self.assertRaises(asyncio.CancelledError):
                            await task
                        result = None
                    else:
                        result = await task
                    # До EOF нет данных приложения. Единственный допустимый ответ — нормальное закрытие.
                    try:
                        tail = await reader.read()
                    except ConnectionResetError:
                        # При отказе по длине акт закрывает сокет до чтения всего тела.
                        if not cancel and result['status'] != 'limit':
                            raise
                        tail = b''
                    if tail:
                        self.assertEqual(len(tail), 8)
                        decoder = self.http.ws.MessageReader(expect_masked=True, max_message=128)
                        self.assertEqual(decoder.feed(tail), [('close', 1000, '')])
                finally:
                    writer.close()
                    with suppress(ConnectionResetError):
                        await writer.wait_closed()
        self.assertNotIn(MARKER, repr(self.notifications(self.kernel)))
        self.assert_no_warnings(self.kernel)
        return result

    async def test_private_explicit_and_filtered_before_return(self):
        with as_module('unrelated'):
            with self.assertRaises(ActNotRegisteredError):
                self.kernel.acts.kernel_get_act_atomic(ACT)
        with as_module(MODULE):
            act = self.kernel.acts.kernel_get_act_atomic(ACT)
            self.assertEqual((act.sync, act.visibility, tuple(act.categories)), (ASYNC, PRIVATE, ('network', 'external')))
        expected = {'status': 'greeting', 'version': '4.7.9', 'protocol_version': '1.0.5'}
        with patch.dict(os.environ, {'HTTP_PROXY': 'http://127.0.0.1:1', 'ALL_PROXY': 'http://127.0.0.1:1',
                                     'NO_PROXY': ''}):
            self.assertEqual(await self.exchange(frame(1, HELLO, mask=False)), expected)
            fragmented = frame(1, HELLO[:13], mask=False, fin=False) + frame(0, HELLO[13:], mask=False)
            self.assertEqual(await self.exchange(fragmented + frame(1, MARKER.encode(), mask=False)), expected)

    async def test_gui_launch_does_not_probe_a_listening_source(self):
        # Реальный слушатель вместо счётчика в коде GUI. Даже уже закрывшийся клиент оставил бы запрос.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
            server.bind(('127.0.0.1', 0))
            server.setblocking(False)
            server.listen()
            with patch.object(self.module, 'ADDRESS', server.getsockname()):
                await self.gui_up(('open_browser', 'false'))
                self.assertEqual((await self.request('GET', '/')).status, 200)
                self.assertEqual((await self.request('GET', '/static/js/app.js')).status, 200)
                with self.assertRaises(BlockingIOError):
                    server.accept()
        self.assert_no_warnings(self.kernel)

    async def test_foreign_payloads_never_cross_boundary(self):
        for text, status in (
            (b'{"type":"keyboard.key.notify.M2A","key":"never-copy-this-marker"}', 'unexpected'),
            (b'{"type":"pointer.motion.notify.M2A","x":1}', 'unexpected'),
            (b'["never-copy-this-marker"]', 'unexpected'),
            (HELLO.replace(b'4.7.9', MARKER.encode()), 'invalid_version'),
            (HELLO.replace(b'1.0.5', '１.２.３'.encode()), 'invalid_version'),
            (HELLO.replace(b'"4.7.9"', b'123'), 'invalid_version'),
            (HELLO[:-1] + b',"type":"other"}', 'invalid'),
            (HELLO[:-1] + b',"other":NaN}', 'invalid'),
            (b'{"item":' + b'[' * 1800 + b']' * 1800, 'invalid'),
            (b'\xff', 'invalid'),
        ):
            with self.subTest(status=status):
                self.assertEqual(await self.exchange(frame(1, text, mask=False)), {'status': status})
        for opcode in (2, 9):
            self.assertEqual(await self.exchange(frame(opcode, MARKER.encode(), mask=False)), {'status': 'unexpected'})
        closed = frame(8, self.http.ws.close_payload(4000, MARKER), mask=False)
        self.assertEqual(await self.exchange(closed), {'status': 'closed'})

    async def test_no_redirect_limits_timeout_cancellation_and_restart(self):
        for head in (b'HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:1/\r\n\r\n',
                     b'HTTP/1.1 101 never-copy-this-marker\r\n\r\n', b'never-copy-this-marker\r\n\r\n'):
            self.assertEqual(await self.exchange(head=head), {'status': 'handshake'})
        self.assertEqual(await self.exchange(head=b'x' * self.module.MAX_HEAD), {'status': 'limit'})
        too_long = frame(1, b'0' * (self.module.MAX_MESSAGE + 1), mask=False)
        self.assertEqual(await self.exchange(too_long), {'status': 'limit'})
        self.assertEqual(await self.exchange(b'\x81', timeout=True), {'status': 'timeout'})
        self.assertIsNone(await self.exchange(b'\x81', cancel=True))
        self.assertEqual((await self.exchange(frame(1, HELLO, mask=False)))['status'], 'greeting')
