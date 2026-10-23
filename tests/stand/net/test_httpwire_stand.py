# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Либа `httpwire` (ТЗ модуля net §5): разбор головы запроса (RFC 9112 §2–§5), способ передачи тела (§6), keep-alive
(§9.3), тело по длине и `chunked` (§7) порционно, сборка головы ответа. Код либы — из копии модуля, загруженной
стендом (навык `modules` §15а: один модуль — одна папка на процесс). Плюс паспорта актов `net` (contract)."""
import importlib

from tests.stand.net._support import NetStandCase, as_module


class HttpwireTest(NetStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.wire = importlib.import_module('modules.net.lib.httpwire')

    def parse(self, raw, max_line=8192, max_headers=65536):
        return self.wire.parse_request_head(raw, max_line=max_line, max_headers=max_headers)

    def assert_status(self, raw, status, **limits):
        with self.assertRaises(self.wire.RequestError) as caught:
            request = self.parse(raw, **limits)
            self.wire.request_body_framing(request)
        self.assertEqual(caught.exception.status, status, caught.exception.detail)

    async def test_request_head(self):
        request = self.parse(b'\r\nPOST /a?b=1 HTTP/1.1\r\nHost: x\r\nX-A: 1\r\nx-a: 2\r\nCookie:  c=1 \r\n'
                             b'Content-Length: 5')
        self.assertEqual((request.method, request.target, request.version), ('POST', '/a?b=1', 'HTTP/1.1'))
        self.assertEqual(request.headers['x-a'], '1, 2', 'повторы — через «, »')
        self.assertEqual(request.headers['cookie'], 'c=1', 'пробелы вокруг значения срезаны')
        self.assertEqual(self.wire.request_body_framing(request), ('length', 5))
        self.assertTrue(self.wire.keep_alive(request))
        lf = self.parse(b'GET / HTTP/1.0\nConnection: keep-alive')
        self.assertTrue(self.wire.keep_alive(lf), 'одиночный LF принимается; HTTP/1.0 — keep-alive только явно')
        self.assertFalse(self.wire.keep_alive(self.parse(b'GET / HTTP/1.1\r\nConnection: close')))
        self.assertEqual(self.wire.find_head_end(b'GET / HTTP/1.1\r\n\r\nrest'), (14, 4))

    async def test_refusals(self):
        self.assert_status(b'GET /' + b'a' * 100 + b' HTTP/1.1', 414, max_line=50)
        self.assert_status(b'GET / HTTP/1.1\r\nX: ' + b'b' * 100, 431, max_headers=50)
        for raw in (b'GET  / HTTP/1.1', b'GET / HTTP/1.1\r\n folded', b'GET / HTTP/1.1\r\nBad Name: 1',
                    b'GET / HTTP/1.1\r\nX : 1', b'GET /\x01 HTTP/1.1', b'GET / HTTP/1.1\r\nX: a\x00b',
                    b'GET / HTTP/x', b'POST / HTTP/1.1\r\nContent-Length: 1\r\nTransfer-Encoding: chunked',
                    b'POST / HTTP/1.1\r\nContent-Length: 1, 2', b'POST / HTTP/1.1\r\nContent-Length: -1',
                    b'POST / HTTP/1.0\r\nTransfer-Encoding: chunked'):
            with self.subTest(raw=raw):
                self.assert_status(raw, 400)
        self.assert_status(b'GET / HTTP/2.0', 505)
        self.assert_status(b'POST / HTTP/1.1\r\nTransfer-Encoding: gzip, chunked', 501)

    async def test_chunked_decoder_portions(self):
        raw = b'5\r\nhello\r\n6;name=v\r\n world\r\n0\r\nTrailer: x\r\n\r\nNEXT'
        for cut in range(1, len(raw)):
            decoder = self.wire.ChunkedDecoder(max_trailers=1024)
            body1, rest1, done1 = decoder.feed(raw[:cut])
            self.assertEqual(rest1, b'') if not done1 else None
            body2, rest2, done2 = decoder.feed(raw[cut:]) if not done1 else (b'', rest1 + raw[cut:], True)
            self.assertEqual((body1 + body2, done2), (b'hello world', True), cut)
            self.assertEqual(rest2, b'NEXT', cut)

    async def test_chunked_decoder_refuses_broken_framing(self):
        for raw in (b'zz\r\n', b'5\r\nhelloXX', b'1' * 2000, b'0\r\n' + b'T: ' + b'x' * 2000 + b'\r\n\r\n'):
            with self.subTest(raw=raw[:20]):
                with self.assertRaises(self.wire.ProtocolError):
                    self.wire.ChunkedDecoder(max_trailers=1024).feed(raw)

    async def test_length_decoder(self):
        decoder = self.wire.LengthDecoder(5)
        self.assertEqual(decoder.feed(b'abc'), (b'abc', b'', False))
        self.assertEqual(decoder.feed(b'deFG'), (b'de', b'FG', True))

    async def test_response_head_and_chunks(self):
        head = self.wire.build_response_head(200, {'Content-Length': '2'}, reason_text='OK')
        self.assertEqual(head, b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\n')
        self.assertEqual(self.wire.build_response_head(299, ()), b'HTTP/1.1 299 \r\n\r\n')
        with self.assertRaises(ValueError):
            self.wire.build_response_head(200, {'X': 'a\r\nInjected: 1'})
        with self.assertRaises(ValueError):
            self.wire.build_response_head(200, {'Bad Name': '1'})
        self.assertEqual(self.wire.encode_chunk(b'abc') + self.wire.last_chunk(), b'3\r\nabc\r\n0\r\n\r\n')
        self.assertEqual(self.wire.encode_chunk(b''), b'', 'пустой кусок не превращается в конец тела')


    async def test_line_splitter(self):
        splitter = self.wire.LineSplitter(8)
        self.assertEqual(splitter.feed(b'data: a\r\nda'), [b'data: a'])
        self.assertEqual(splitter.feed(b'ta: b\n\nlast'), [b'data: b', b''])
        self.assertEqual((splitter.finish(), splitter.finish()), (b'last', None))
        with self.assertRaises(self.wire.LineTooLongError):
            self.wire.LineSplitter(4).feed(b'12345')
        self.assertTrue(issubclass(self.wire.LineTooLongError, ConnectionError), 'для повторов — обрыв')

    async def test_response_head_and_framing(self):
        response = self.wire.parse_response_head(b'HTTP/1.1 200 OK\r\nContent-Length: 3\r\nSet-Cookie: a\r\n'
                                                 b'Set-Cookie: b', max_line=100, max_headers=1000)
        self.assertEqual((response.status, response.reason, response.headers['set-cookie']), (200, 'OK', 'a\nb'))
        self.assertEqual(self.wire.response_body_framing('GET', response), ('length', 3))
        self.assertEqual(self.wire.response_body_framing('HEAD', response), ('none', None))
        for raw in (b'HTTP/1.1 20 OK', b'HTTP/2 200 OK', b'HTTP/1.1 200 OK\r\nBad Name: 1'):
            with self.assertRaises(self.wire.ProtocolError):
                self.wire.parse_response_head(raw, max_line=100, max_headers=1000)
        gzip = self.wire.parse_response_head(b'HTTP/1.1 200 OK\r\nTransfer-Encoding: gzip', max_line=100,
                                             max_headers=1000)
        with self.assertRaises(self.wire.ProtocolError):
            self.wire.response_body_framing('GET', gzip)
        self.assertEqual(self.wire.build_request_head('GET', '/x', {'Host': 'h'}),
                         b'GET /x HTTP/1.1\r\nHost: h\r\n\r\n')

    async def test_proxy_rules(self):
        proxy = self.wire.proxy
        environ = {'HTTPS_PROXY': 'http://upper:1', 'https_proxy': 'http://lower:2', 'HTTP_PROXY': 'http://plain:3',
                   'NO_PROXY': '.lan, localhost:8080'}
        self.assertEqual(proxy.environment_proxy('https', environ), 'http://lower:2', 'нижний регистр сильнее')
        self.assertIsNone(proxy.environment_proxy('http', dict(environ, REQUEST_METHOD='GET')), 'httpoxy')
        self.assertTrue(proxy.bypass('box.lan', 80, proxy.bypass_list(environ)))
        self.assertTrue(proxy.bypass('localhost', 8080, proxy.bypass_list(environ)))
        self.assertFalse(proxy.bypass('localhost', 80, proxy.bypass_list(environ)))
        self.assertEqual((proxy.choose(None, ''), proxy.choose('', 'http://s'), proxy.choose(None, 'http://s')),
                         (None, '', 'http://s'))
        self.assertEqual(proxy.connect_request('::1', 443), b'CONNECT [::1]:443 HTTP/1.1\r\nHost: [::1]:443\r\n\r\n')


    async def test_websocket_frames_and_handshake(self):
        ws = self.wire.ws
        self.assertEqual(ws.accept_for('dGhlIHNhbXBsZSBub25jZQ=='), 's3pPLMBiTxaQ9kYGzzhZRbK+xOo=', 'RFC 6455 §1.3')
        for size in (0, 125, 126, 65535, 65536):
            with self.subTest(size=size):
                payload = bytes(range(256)) * (size // 256) + bytes(range(size % 256))
                reader = ws.MessageReader(expect_masked=True, max_message=1 << 20)
                raw = ws.build_frame(ws.OP_BINARY, payload, mask_key=b'\x01\x02\x03\x04')
                events = [event for cut in range(0, len(raw), 1000) for event in reader.feed(raw[cut:cut + 1000])]
                self.assertEqual(events, [('binary', payload)])
        reader = ws.MessageReader(expect_masked=False, max_message=10)
        for raw, code in ((b'\xc1\x00', 1002), (b'\x89\x7e\x00\x7e', 1002), (b'\x82\x0b' + b'x' * 11, 1009),
                          (b'\x81\x02\xff\xfe', 1007), (b'\x80\x00', 1002), (b'\x88\x01\x00', 1002)):
            with self.subTest(raw=raw[:4]):
                with self.assertRaises(ws.WsError) as caught:
                    ws.MessageReader(expect_masked=False, max_message=10).feed(raw)
                self.assertEqual(caught.exception.code, code)
        self.assertEqual(reader.feed(b'\x88\x00'), [('close', 1005, '')])
        with self.assertRaises(ValueError):
            ws.close_payload(1005)
        with self.assertRaises(ws.HandshakeError):
            ws.check_client_request('GET', 'HTTP/1.1', {'upgrade': 'websocket', 'connection': 'Upgrade',
                                                         'sec-websocket-version': '13', 'sec-websocket-key': 'short'})


    async def test_fuzz_fails_diagnosably(self):
        """Fuzz разбора (ТЗ §8): случайные и испорченные входы — только диагностируемые отказы либы."""
        import random
        rng = random.Random(905)
        wire = self.wire
        seeds = (b'GET /a HTTP/1.1\r\nHost: x\r\nContent-Length: 3', b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked',
                 b'5\r\nhello\r\n0\r\n\r\n', wire.ws.build_frame(wire.ws.OP_TEXT, b'hi', mask_key=b'abcd'))
        allowed = (wire.RequestError, wire.ProtocolError)
        for _ in range(600):
            seed = bytearray(rng.choice(seeds))
            for _flip in range(rng.randint(1, 4)):
                seed[rng.randrange(len(seed))] = rng.randrange(256)
            data = bytes(seed) if rng.random() < 0.7 else rng.randbytes(rng.randint(0, 64))
            for parse in (lambda: wire.request_body_framing(self.parse(data)),
                          lambda: wire.parse_response_head(data, max_line=100, max_headers=1000),
                          lambda: wire.ChunkedDecoder(max_trailers=100).feed(data),
                          lambda: wire.ws.MessageReader(expect_masked=True, max_message=100).feed(data)):
                try:
                    parse()
                except allowed:
                    pass


class PassportsTest(NetStandCase):
    async def test_act_passports(self):
        """Паспорта актов (contract): все асинхронные; категории; открывающий — обёрнутый; заголовки — секрет."""
        with as_module('consumer'):
            acts = {name: self.kernel.acts.kernel_get_act_atomic(name) for name in (
                'net.http_server.listen', 'net.http_server.accept.begin', 'net.http_server.accept.next',
                'net.http_server.accept.finish', 'net.http_server.send', 'net.http_server.close')}
        for name, act in acts.items():
            self.assertEqual((act.sync, act.categories), ('async', ('network', 'external')), name)
        self.assertEqual(acts['net.http_server.listen'].kind, 'wrapped')
        secret = {argument.name for argument in acts['net.http_server.send'].arguments if argument.secret}
        self.assertEqual(secret, {'headers'})
