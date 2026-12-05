# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд HTTP-клиента модуля `net` (ТЗ модуля net §6.5 «HTTP-клиент», §8): клиент против заглушки-сервера оснастки —
запрос-ответ, код как данные, тело по длине / chunked / до закрытия, поток порциями, потолок тела, `finish` при висящем
`next`, сроки, отказ подключения; пул (повторное использование, `Connection: close`, несвежее — повтор по настройке);
прокси HTTP с авторизацией, туннель `CONNECT` к слушателю `net` с TLS, отказ прокси, окружение и `NO_PROXY`;
сторож утечек; отказы по аргументам; паспорта."""
import asyncio
import base64
import os
import ssl

from kernel.acts.errors import ActRefusedValueError, TalonError
from tests.stand.net._support import TLS_CERT, TLS_KEY, NetStandCase, as_module, free_port

ACTS = ('net.http_client.request', 'net.http_client.stream.begin', 'net.http_client.stream.next',
        'net.http_client.stream.finish')
DEADLINE = 10.0
#: Переменные окружения прокси: тест чистит их на время и возвращает как были.
PROXY_VARIABLES = ('HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY', 'http_proxy', 'https_proxy', 'no_proxy', 'ALL_PROXY',
                   'all_proxy', 'REQUEST_METHOD', 'SSL_CERT_FILE')


def reply(status=200, body=b'', headers=(), reason='OK'):
    lines = [f'HTTP/1.1 {status} {reason}'] + [f'{name}: {value}' for name, value in headers]
    if not any(name.lower() in ('content-length', 'transfer-encoding') for name, _value in headers):
        lines.append(f'Content-Length: {len(body)}')
    return ('\r\n'.join(lines) + '\r\n\r\n').encode('latin-1') + body


class Stub:
    """Сервер оснастки: принимает запросы, записывает их и отвечает по сценарию `respond(запрос) → байты | None`
    (`None` — закрыть соединение, не ответив). Считает соединения."""

    def __init__(self, respond):
        self.respond = respond
        self.requests = []
        self.connections = 0
        self.closed_by_peer = asyncio.Event()
        self.server = None
        self.port = None

    async def start(self, tls=None):
        self.server = await asyncio.start_server(self._serve, '127.0.0.1', 0, ssl=tls)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    @property
    def url(self):
        return f'http://127.0.0.1:{self.port}'

    async def _serve(self, reader, writer):
        self.connections += 1
        number = self.connections
        try:
            while True:
                try:
                    head = await reader.readuntil(b'\r\n\r\n')
                except (asyncio.IncompleteReadError, ConnectionError):
                    self.closed_by_peer.set()
                    return
                lines = head.decode('latin-1').split('\r\n')
                method, target, _version = lines[0].split(' ')
                headers = {}
                for line in lines[1:]:
                    if line:
                        name, _colon, value = line.partition(':')
                        headers[name.strip().lower()] = value.strip()
                body = await reader.readexactly(int(headers.get('content-length', '0')))
                request = {'method': method, 'target': target, 'headers': headers, 'body': body,
                           'connection': number, 'reader': reader, 'writer': writer,
                           'tls': writer.get_extra_info('ssl_object')}
                self.requests.append(request)
                answer = self.respond(request)
                if asyncio.iscoroutine(answer):
                    answer = await answer
                if answer is None:
                    return
                writer.write(answer)
                await writer.drain()
        finally:
            writer.close()

    def close(self):
        self.server.close()


class ClientStandCase(NetStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        saved = {name: os.environ.get(name) for name in PROXY_VARIABLES}
        for name in PROXY_VARIABLES:
            os.environ.pop(name, None)
        self.addCleanup(self._restore_environment, saved)

    @staticmethod
    def _restore_environment(saved):
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

    async def stub(self, respond, tls=None):
        stub = await Stub(respond).start(tls)
        self.addCleanup(stub.close)
        return stub

    async def request(self, method, url, headers=None, body=b'', timeout=None, connect_timeout=None, proxy=None,
                      module='consumer'):
        return await self.act('net.http_client.request', method, url, headers, body, timeout, connect_timeout, proxy,
                              module=module)

    async def stream(self, method, url, headers=None, body=b'', timeout=None, connect_timeout=None, proxy=None):
        return await self.act('net.http_client.stream.begin', method, url, headers, body, timeout, connect_timeout,
                              proxy)

    async def read_stream(self, talon):
        out = b''
        pieces = 0
        while True:
            piece = await self.act('net.http_client.stream.next', talon)
            out += piece['data']
            pieces += 1
            if piece['done']:
                return out, pieces


class RequestTest(ClientStandCase):
    async def test_request_returns_status_headers_and_body(self):
        stub = await self.stub(lambda request: reply(200, b'hello', (('X-Answer', '42'), ('Set-Cookie', 'a=1'),
                                                                     ('Set-Cookie', 'b=2'))))
        result = await self.request('GET', stub.url + '/path?q=1', {'X-Token': 'secret'})
        self.assertEqual((result['status'], result['body']), (200, b'hello'))
        self.assertEqual(result['headers']['x-answer'], '42', 'имена — нижним регистром')
        self.assertEqual(result['headers']['set-cookie'], 'a=1\nb=2', 'куки — через перевод строки')
        seen = stub.requests[0]
        self.assertEqual((seen['method'], seen['target']), ('GET', '/path?q=1'))
        self.assertEqual(seen['headers']['host'], f'127.0.0.1:{stub.port}')
        self.assertEqual(seen['headers']['x-token'], 'secret')
        self.assertNotIn('content-length', seen['headers'], 'GET без тела — без длины')
        self.assert_no_warnings(self.kernel)

    async def test_post_body_text_and_length(self):
        stub = await self.stub(lambda request: reply(201, request['body']))
        result = await self.request('post', stub.url + '/', {'Content-Type': 'text/plain'}, 'привет')
        self.assertEqual((result['status'], result['body']), (201, 'привет'.encode()))
        self.assertEqual(stub.requests[0]['headers']['content-length'], str(len('привет'.encode())))
        empty = await self.request('POST', stub.url + '/')
        self.assertEqual(empty['status'], 201)
        self.assertEqual(stub.requests[1]['headers']['content-length'], '0', 'POST — длина и при пустом теле')

    async def test_status_is_data_and_bodies_of_every_framing(self):
        answers = iter((reply(404, b'nope', reason='Not Found'),
                        b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n'
                        b'3\r\nabc\r\n2;x=y\r\nde\r\n0\r\nT: 1\r\n\r\n',
                        b'HTTP/1.1 100 Continue\r\n\r\nHTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok',
                        b'HTTP/1.1 200 OK\r\nConnection: close\r\n\r\nuntil close'))

        def respond(request):
            answer = next(answers)
            if b'until close' in answer:
                request['writer'].write(answer)
                return None
            return answer
        stub = await self.stub(respond)
        self.assertEqual((await self.request('GET', stub.url + '/'))['status'], 404, 'код ответа — данные')
        self.assertEqual((await self.request('GET', stub.url + '/'))['body'], b'abcde', 'chunked собран')
        self.assertEqual((await self.request('GET', stub.url + '/'))['body'], b'ok', '1xx пропущен')
        self.assertEqual((await self.request('GET', stub.url + '/'))['body'], b'until close', 'тело до закрытия')

    async def test_head_response_has_no_body(self):
        stub = await self.stub(lambda request: b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n')
        result = await self.request('HEAD', stub.url + '/')
        self.assertEqual((result['status'], result['body'], result['headers']['content-length']), (200, b'', '100'))


class StreamTest(ClientStandCase):
    async def test_stream_reads_the_body_in_portions(self):
        body = bytes(range(256)) * 1024                        # 256 КБ — несколько порций
        stub = await self.stub(lambda request: reply(200, body))
        begin = await self.stream('GET', stub.url + '/big')
        self.assertEqual((begin['status'], begin['headers']['content-length']), (200, str(len(body))))
        data, pieces = await self.read_stream(begin['talon'])
        self.assertEqual(data, body)
        self.assertGreater(pieces, 1, 'порции — не больше 64 КБ')
        await self.act('net.http_client.stream.finish', begin['talon'])
        with self.assertRaises(TalonError):
            await self.act('net.http_client.stream.next', begin['talon'])
        self.assert_no_warnings(self.kernel)

    async def test_deadlines_and_raw_heads_belong_to_one_stream(self):
        head = b'HTTP/1.1 200 OK\r\nContent-Length: 1\r\nX-R: first\r\nX-R: second\r\n\r\n'
        stub = await self.stub(lambda req: head + b'x')
        clock = self.kernel.acts.kernel_get_act_atomic('sys.time.monotonic')
        now = clock.run().value
        args = ('GET', stub.url, {}, b'', None, None, '', 'stdlib')
        for deadlines in ((now - 1, None), (None, now - 1)):
            with self.assertRaises(TimeoutError):
                await self.act('net.http_client.stream.begin', *args, True, *deadlines)
        self.assertEqual(stub.requests, [])
        first = await self.act('net.http_client.stream.begin', *args, True, now + 5, now + 5)
        self.assertEqual(first['head_bytes'], head)
        self.assertEqual(await self.read_stream(first['talon']), (b'x', 1))
        await self.act('net.http_client.stream.finish', first['talon'])
        second = await self.stream('GET', stub.url)
        self.assertEqual(set(second), {'talon', 'status', 'headers'})
        self.assertEqual(await self.read_stream(second['talon']), (b'x', 1))
        await self.act('net.http_client.stream.finish', second['talon'])
        self.assertEqual(stub.connections, 1)

    async def test_finish_wakes_a_hanging_next(self):
        async def respond(request):
            request['writer'].write(b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n')
            await request['writer'].drain()
            await asyncio.sleep(DEADLINE * 3)                  # тело не идёт
        stub = await self.stub(respond)
        begin = await self.stream('GET', stub.url + '/')
        hanging = asyncio.get_running_loop().create_task(self.act('net.http_client.stream.next', begin['talon']))
        await asyncio.sleep(0.2)
        started = asyncio.get_running_loop().time()
        await self.act('net.http_client.stream.finish', begin['talon'])
        with self.assertRaises(ConnectionAbortedError):
            await asyncio.wait_for(hanging, DEADLINE)
        self.assertLess(asyncio.get_running_loop().time() - started, 2.0, 'читающий проснулся сразу')


class LimitsTest(ClientStandCase):
    OVERRIDES = {('limits', 'max_body_mb'): 1}

    async def test_body_over_the_cap_is_refused_not_cut(self):
        stub = await self.stub(lambda request: reply(200, b'x' * (1024 * 1024 + 1)))
        with self.assertRaises(OSError) as caught:
            await self.request('GET', stub.url + '/')
        self.assertEqual(type(caught.exception).__name__, 'ResponseTooLargeError')
        begin = await self.stream('GET', stub.url + '/')
        data, _pieces = await self.read_stream(begin['talon'])
        self.assertEqual(len(data), 1024 * 1024 + 1, 'потоком — без потолка')
        await self.act('net.http_client.stream.finish', begin['talon'])

    async def test_silence_is_a_timeout_and_nobody_listening_is_refused(self):
        async def respond(request):
            await asyncio.sleep(DEADLINE * 3)
        stub = await self.stub(respond)
        with self.assertRaises(TimeoutError):
            await self.request('GET', stub.url + '/', timeout=0.5)
        with self.assertRaises(ConnectionRefusedError):
            await self.request('GET', f'http://127.0.0.1:{free_port()}/')


class PoolTest(ClientStandCase):
    async def test_connection_is_reused_unless_the_server_closes_it(self):
        closing = []

        def respond(request):
            headers = (('Connection', 'close'),) if closing else ()
            return reply(200, b'ok', headers)
        stub = await self.stub(respond)
        for _ in range(3):
            await self.request('GET', stub.url + '/')
        self.assertEqual(stub.connections, 1, 'keep-alive: одно соединение на три запроса')
        closing.append(True)
        await self.request('GET', stub.url + '/')
        await self.request('GET', stub.url + '/')
        self.assertEqual(stub.connections, 2, 'после Connection: close — новое соединение')

    async def test_stale_pooled_connection_is_retried_on_a_new_one(self):
        def respond(request):
            if request['connection'] == 1 and len(stub.requests) == 2:
                return None                                   # сервер закрыл простаивающее, запрос не обработан
            return reply(200, b'ok')
        stub = await self.stub(respond)
        await self.request('GET', stub.url + '/')
        result = await self.request('POST', stub.url + '/', None, b'once')
        self.assertEqual(result['body'], b'ok')
        self.assertEqual(stub.connections, 2, 'повтор — на новом соединении')
        self.assertEqual([request['connection'] for request in stub.requests], [1, 1, 2])


class NoRetryTest(ClientStandCase):
    OVERRIDES = {('client', 'stale_retries'): 0}

    async def test_without_retries_a_stale_connection_is_a_connection_error(self):
        def respond(request):
            return None if len(stub.requests) == 2 else reply(200, b'ok')
        stub = await self.stub(respond)
        await self.request('GET', stub.url + '/')
        with self.assertRaises(ConnectionError):
            await self.request('GET', stub.url + '/')


class ProxyTest(ClientStandCase):
    async def test_http_goes_to_the_proxy_with_the_full_address(self):
        proxy = await self.stub(lambda request: reply(200, b'via proxy'))
        result = await self.request('GET', 'http://upstream.invalid:8080/a?b=1', None, b'', None, None,
                                    f'http://user:p%40ss@127.0.0.1:{proxy.port}')
        self.assertEqual(result['body'], b'via proxy')
        seen = proxy.requests[0]
        self.assertEqual(seen['target'], 'http://upstream.invalid:8080/a?b=1')
        self.assertEqual(seen['headers']['host'], 'upstream.invalid:8080')
        self.assertEqual(seen['headers']['proxy-authorization'], 'Basic ' + base64.b64encode(b'user:p@ss').decode())

    async def test_environment_proxy_and_no_proxy(self):
        proxy = await self.stub(lambda request: reply(200, b'proxy'))
        direct = await self.stub(lambda request: reply(200, b'direct'))
        os.environ['HTTP_PROXY'] = f'127.0.0.1:{proxy.port}'
        self.assertEqual((await self.request('GET', direct.url + '/'))['body'], b'proxy', 'окружение')
        self.assertEqual((await self.request('GET', direct.url + '/', proxy=''))['body'], b'direct', '"" — напрямую')
        os.environ['NO_PROXY'] = 'example.org, 127.0.0.1'
        self.assertEqual((await self.request('GET', direct.url + '/'))['body'], b'direct', 'NO_PROXY')

    async def test_https_tunnel_through_connect_to_a_tls_listener(self):
        os.environ['SSL_CERT_FILE'] = TLS_CERT                # доверять паре стенда (проверку TLS не отключить)
        listener = await self.listen(None, TLS_CERT, TLS_KEY)

        async def handler(item):
            await self.send(item['session'], 200, None, b'secure ' + item['path'].encode())
        task = await self.serve(listener, handler)
        tls_port = self.port

        async def tunnel(request):
            upstream_reader, upstream_writer = await asyncio.open_connection('127.0.0.1', tls_port)
            request['writer'].write(b'HTTP/1.1 200 Connection established\r\n\r\n')
            await request['writer'].drain()

            async def pipe(reader, writer):
                try:
                    while data := await reader.read(65536):
                        writer.write(data)
                        await writer.drain()
                except ConnectionError:
                    pass
                finally:
                    writer.close()
            await asyncio.gather(pipe(request['reader'], upstream_writer), pipe(upstream_reader, request['writer']))
            return None
        proxy = await self.stub(tunnel)
        result = await self.request('GET', f'https://localhost:{tls_port}/inside', None, b'', None, None,
                                    f'http://127.0.0.1:{proxy.port}')
        self.assertEqual(result['body'], b'secure /inside')
        connect = proxy.requests[0]
        self.assertEqual((connect['method'], connect['target']), ('CONNECT', f'localhost:{tls_port}'))
        direct = await self.request('GET', f'https://localhost:{tls_port}/direct', proxy='')
        self.assertEqual(direct['body'], b'secure /direct', 'net ↔ net по TLS напрямую')
        task.cancel()

    async def test_tls_speaks_like_a_browser(self):
        """Решения владельца 09.11: клиент называет в рукопожатии `http/1.1` (ALPN) и предлагает шифры TLS 1.2 в
        порядке Chrome — сервер, уважающий выбор клиента, берёт первый подходящий (у пары стенда — ECDSA)."""
        os.environ['SSL_CERT_FILE'] = TLS_CERT
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(TLS_CERT, TLS_KEY)
        context.maximum_version = ssl.TLSVersion.TLSv1_2          # шифры TLS 1.3 OpenSSL выбирает сам
        context.options &= ~ssl.OP_CIPHER_SERVER_PREFERENCE        # выбор — за клиентом, как у большинства сайтов
        context.set_alpn_protocols(['h2', 'http/1.1'])
        stub = await self.stub(lambda request: reply(200, b'ok'), tls=context)
        result = await self.request('GET', f'https://localhost:{stub.port}/', proxy='')
        self.assertEqual(result['body'], b'ok')
        tls = stub.requests[0]['tls']
        self.assertEqual(tls.selected_alpn_protocol(), 'http/1.1', 'h2 не назван — клиент его не умеет')
        self.assertEqual(tls.cipher()[0], 'ECDHE-ECDSA-AES128-GCM-SHA256',
                         'первый шифр Chrome (у OpenSSL по умолчанию первым был бы AES256)')

    async def test_proxy_refusing_the_tunnel(self):
        proxy = await self.stub(lambda request: reply(407, b'', reason='Proxy Authentication Required'))
        with self.assertRaises(ConnectionRefusedError):
            await self.request('GET', 'https://upstream.invalid/', None, b'', None, None,
                               f'http://127.0.0.1:{proxy.port}')


class ArgumentsTest(ClientStandCase):
    async def test_wrong_arguments_are_refused(self):
        stub = await self.stub(lambda request: reply(200))
        for args in (('BREW', stub.url), ('GET', 'ftp://x/'), ('GET', ''), ('GET', 'http://u:p@x/'),
                     ('GET', stub.url, {'Connection': 'close'}), ('GET', stub.url, {'Transfer-Encoding': 'chunked'}),
                     ('POST', stub.url, {'Content-Length': '9'}, b'abc'), ('GET', stub.url, {'X': 'a\r\nB: 1'}),
                     ('GET', stub.url, None, b'', -1)):
            with self.subTest(args=args):
                with self.assertRaises(ActRefusedValueError):
                    await self.request(*args)
        self.assertEqual(stub.requests, [], 'отказ — до сети')

    async def test_passports(self):
        with as_module('consumer'):
            acts = {name: self.kernel.acts.kernel_get_act_atomic(name) for name in ACTS}
        for name, act in acts.items():
            self.assertEqual((act.sync, act.categories), ('async', ('network', 'external')), name)
        self.assertEqual((acts['net.http_client.request'].kind, acts['net.http_client.stream.begin'].kind),
                         ('wrapped', 'wrapped'))
        for name in ('net.http_client.request', 'net.http_client.stream.begin'):
            secret = {argument.name for argument in acts[name].arguments if argument.secret}
            self.assertEqual(secret, {'headers'}, name)


class LeakGuardTest(ClientStandCase):
    async def test_open_stream_dies_with_the_tool_that_opened_it(self):
        async def respond(request):
            request['writer'].write(b'HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n')
            await request['writer'].drain()
            try:
                await request['reader'].read()                # ждём, пока клиент закроет
            finally:
                stub.closed_by_peer.set()
        stub = await self.stub(respond)
        url = stub.url + '/'

        async def opener():
            act = self.kernel.acts.kernel_get_act_atomic('net.http_client.stream.begin')
            await act.run_async('GET', url)
            return 'opened'

        self.register(self.kernel, 'opener', opener, external=True)
        await self.run_tool(self.kernel, self.root, 'opener')
        await asyncio.wait_for(stub.closed_by_peer.wait(), DEADLINE)
        self.assertTrue(await self.wait_for(lambda: self.notifications(self.kernel, code='net.resources_released')))
