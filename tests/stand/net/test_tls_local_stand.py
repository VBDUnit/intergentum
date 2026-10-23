# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд Э2 модуля `net` (ТЗ модуля net §6.5, §8): слушатель с TLS на самоподписанной паре оснастки — запрос-ответ и
keep-alive поверх TLS, клиент без TLS не роняет слушатель, битая пара — `OSError` и оповещение оператору;
`net.local.addresses` — петлевой адрес есть, поля и порядок."""
import ipaddress
import os

from tests.stand.net._support import TLS_CERT, TLS_KEY, Client, NetStandCase, as_module, port_is_free


def get(path='/'):
    return b'GET ' + path.encode() + b' HTTP/1.1\r\nHost: localhost\r\n\r\n'


class TlsListenerTest(NetStandCase):
    async def serve_echo(self, listener):
        async def handler(item):
            await self.send(item['session'], 200, None, f'tls {item["path"]}'.encode())
        return await self.serve(listener, handler)

    async def test_request_over_tls_and_keep_alive(self):
        listener = await self.listen(None, TLS_CERT, TLS_KEY)
        task = await self.serve_echo(listener)
        client = await Client.connect(self.port, tls=True)
        await client.send(get('/a'))
        self.assertEqual(await client.response(), (200, {'content-length': '6'}, b'tls /a'))
        await client.send(get('/b'))
        status, _headers, body = await client.response()
        self.assertEqual((status, body), (200, b'tls /b'), 'keep-alive поверх TLS')
        client.close()
        task.cancel()
        self.assert_no_warnings(self.kernel)

    async def test_plain_client_does_not_break_the_tls_listener(self):
        listener = await self.listen(None, TLS_CERT, TLS_KEY)
        task = await self.serve_echo(listener)
        plain = await Client.connect(self.port)
        await plain.send(get())
        self.assertTrue(await plain.closed(), 'рукопожатие не состоялось — соединение закрыто')
        plain.close()
        client = await Client.connect(self.port, tls=True)
        await client.send(get('/after'))
        status, _headers, body = await client.response()
        self.assertEqual((status, body), (200, b'tls /after'), 'слушатель жив и принимает дальше')
        client.close()
        task.cancel()

    async def test_broken_pair_is_an_os_error_and_an_operator_notice(self):
        missing = os.path.join(os.path.dirname(TLS_CERT), 'missing_key.pem')
        for cert, key in ((TLS_CERT, missing), (TLS_CERT, TLS_CERT)):
            with self.subTest(key=os.path.basename(key)):
                with self.assertRaises(OSError):
                    await self.listen(None, cert, key)
        self.assertEqual(len(self.notifications(self.kernel, code='net.tls_config_error')), 2)
        self.assertTrue(port_is_free(self.port), 'пара не поднялась — порт не занят')


class LocalAddressesTest(NetStandCase):
    async def test_addresses_have_loopback_and_fields(self):
        rows = await self.act('net.local.addresses')
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(set(row), {'address', 'family', 'loopback', 'private', 'interface'})
            parsed = ipaddress.ip_address(row['address'])
            self.assertEqual(row['family'], 'ipv4' if parsed.version == 4 else 'ipv6')
            self.assertEqual((row['loopback'], row['private']), (parsed.is_loopback, parsed.is_private))
            self.assertIsInstance(row['interface'], (str, type(None)))
        self.assertIn('127.0.0.1', [row['address'] for row in rows])
        self.assertEqual(len({row['address'] for row in rows}), len(rows), 'без повторов')
        flags = [row['loopback'] for row in rows]
        self.assertEqual(flags, sorted(flags), 'петлевые — последними')
        self.assert_no_warnings(self.kernel)

    async def test_passport_is_local_and_async(self):
        with as_module('consumer'):
            act = self.kernel.acts.kernel_get_act_atomic('net.local.addresses')
        self.assertEqual((act.sync, act.categories, act.kind, act.arguments), ('async', ('network', 'local'), 'bare',
                                                                               ()))

