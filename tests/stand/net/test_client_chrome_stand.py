# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд соединения «как Chrome» HTTP-клиента `net` (ТЗ встройки chromewire 10.11 §2.2–2.8): аргумент `wire` и
настройка `[client].wire`; TLS 1.3 с выбором ALPN и первым шифром Chrome у заглушки-сервера с TLS; заголовки
вызывающего доходят в его порядке; одно скачивание — одно соединение, повторный заход — по билету TLS 1.3 (общее
хранилище модуля); туннель `CONNECT` через прокси; отказ сертификата (корней стенда нет) — ответ мира; `http://` —
обычным путём; поток порциями и `finish` при висящем `next`; публичная `net_chrome_version`.

HTTP/2 против сервера здесь не проверяется: сервера h2 на stdlib у оснастки нет; h2 либы проверен её тестами
(поставка chromewire) и вживую."""
import asyncio
import os
import ssl

from kernel.acts.errors import ActRefusedValueError
from tests.stand.net._support import TLS_CERT, TLS_KEY, as_module
from tests.stand.net.test_client_stand import DEADLINE, ClientStandCase, reply


def tls_server(alpn=('http/1.1',)):
    """Контекст сервера заглушки: пара стенда, билеты TLS 1.3 (OpenSSL выдаёт их сам), ALPN по выбору."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(TLS_CERT, TLS_KEY)
    context.set_alpn_protocols(list(alpn))
    context.options &= ~ssl.OP_CIPHER_SERVER_PREFERENCE        # выбор шифра — за клиентом, как у большинства сайтов
    return context


class ChromeCase(ClientStandCase):
    async def chrome(self, method, url, headers=None, body=b'', proxy='', wire='chrome'):
        return await self.act('net.http_client.request', method, url, headers, body, None, None, proxy, wire,
                              module='consumer')

    def trust_stand(self):
        os.environ['SSL_CERT_FILE'] = TLS_CERT     # корни ОС для стенда — его пара (проверку не отключить)


class ChromeRequestTest(ChromeCase):
    async def test_request_speaks_tls13_like_chrome_and_keeps_header_order(self):
        self.trust_stand()
        stub = await self.stub(lambda request: reply(200, b'chrome ok', (('Set-Cookie', 'a=1'), ('Set-Cookie', 'b=2'))),
                               tls=tls_server())
        headers = {'User-Agent': 'Mozilla/5.0 test', 'Accept': 'text/html', 'Accept-Language': 'ru'}
        result = await self.chrome('GET', f'https://localhost:{stub.port}/page?x=1', headers)
        self.assertEqual((result['status'], result['body']), (200, b'chrome ok'))
        self.assertEqual(result['headers']['set-cookie'], 'a=1\nb=2', 'повторы — по правилу httpwire')
        seen = stub.requests[0]
        self.assertEqual(seen['target'], '/page?x=1')
        self.assertEqual(seen['tls'].version(), 'TLSv1.3')
        self.assertEqual(seen['tls'].selected_alpn_protocol(), 'http/1.1')
        self.assertEqual(seen['tls'].cipher()[0], 'TLS_AES_128_GCM_SHA256', 'первый шифр TLS 1.3 у Chrome')
        names = [name for name in seen['headers'] if name != 'host']
        self.assertEqual(names, ['user-agent', 'accept', 'accept-language'], 'порядок вызывающего')
        self.assertEqual(seen['headers']['host'], f'localhost:{stub.port}')

    async def test_post_body_reaches_the_server(self):
        self.trust_stand()
        stub = await self.stub(lambda request: reply(201, request['body'][::-1]), tls=tls_server())
        result = await self.chrome('POST', f'https://localhost:{stub.port}/', {'Content-Type': 'text/plain'}, b'abc')
        self.assertEqual((result['status'], result['body']), (201, b'cba'))
        self.assertEqual(stub.requests[0]['headers']['content-length'], '3')

    async def test_second_download_resumes_by_ticket_on_a_new_connection(self):
        """Одно скачивание — одно соединение и своё существо; билет из общего хранилища модуля переживает
        скачивание — второй заход на сайт по билету (как повторный заход Chrome)."""
        self.trust_stand()
        stub = await self.stub(lambda request: reply(200, b'ok'), tls=tls_server())
        url = f'https://localhost:{stub.port}/'
        await self.chrome('GET', url)
        await self.chrome('GET', url)
        self.assertEqual(stub.connections, 2, 'соединение «как Chrome» в пул не кладётся')
        self.assertEqual([request['tls'].session_reused for request in stub.requests], [False, True])

    async def test_tunnel_through_the_proxy(self):
        self.trust_stand()
        upstream = await self.stub(lambda request: reply(200, b'inside'), tls=tls_server())

        async def tunnel(request):
            reader, writer = await asyncio.open_connection('127.0.0.1', upstream.port)
            request['writer'].write(b'HTTP/1.1 200 Connection established\r\n\r\n')
            await request['writer'].drain()

            async def pipe(source, target):
                try:
                    while data := await source.read(65536):
                        target.write(data)
                        await target.drain()
                except ConnectionError:
                    pass
                finally:
                    target.close()
            await asyncio.gather(pipe(request['reader'], writer), pipe(reader, request['writer']))
            return None
        proxy = await self.stub(tunnel)
        result = await self.chrome('GET', f'https://localhost:{upstream.port}/', proxy=f'http://127.0.0.1:{proxy.port}')
        self.assertEqual(result['body'], b'inside')
        self.assertEqual((proxy.requests[0]['method'], proxy.requests[0]['target']),
                         ('CONNECT', f'localhost:{upstream.port}'))

    async def test_untrusted_certificate_is_an_answer_of_the_world(self):
        os.environ['SSL_CERT_FILE'] = os.devnull       # пара стенда не среди корней
        stub = await self.stub(lambda request: reply(200, b'never'), tls=tls_server())
        with self.assertRaises(OSError) as caught:
            await self.chrome('GET', f'https://localhost:{stub.port}/')
        self.assertIn('сертификат', str(caught.exception))
        self.assertEqual(stub.requests, [])

    async def test_plain_http_goes_the_usual_way(self):
        stub = await self.stub(lambda request: reply(200, b'plain'))
        result = await self.chrome('GET', stub.url + '/')
        self.assertEqual(result['body'], b'plain')

    async def test_wire_is_checked_and_defaults_to_the_setting(self):
        stub = await self.stub(lambda request: reply(200, b'x'))
        with self.assertRaises(ActRefusedValueError):
            await self.chrome('GET', stub.url + '/', wire='firefox')
        result = await self.request('GET', stub.url + '/')            # без аргумента — настройка: stdlib
        self.assertEqual(result['body'], b'x')


class ChromeStreamTest(ChromeCase):
    async def test_stream_in_portions_and_finish_wakes_a_hanging_next(self):
        self.trust_stand()
        body = bytes(range(256)) * 1024
        release = asyncio.Event()

        async def respond(request):
            if request['target'] == '/hang':
                request['writer'].write(b'HTTP/1.1 200 OK\r\nContent-Length: 10\r\n\r\n12345')
                await request['writer'].drain()
                await release.wait()
                return None
            return reply(200, body)
        stub = await self.stub(respond, tls=tls_server())
        opened = await self.act('net.http_client.stream.begin', 'GET', f'https://localhost:{stub.port}/', None, b'',
                                None, None, '', 'chrome')
        data, pieces = await self.read_stream(opened['talon'])
        await self.act('net.http_client.stream.finish', opened['talon'])
        self.assertEqual(data, body)
        self.assertGreater(pieces, 1)
        hanging = await self.act('net.http_client.stream.begin', 'GET', f'https://localhost:{stub.port}/hang', None,
                                 b'', None, None, '', 'chrome')
        first = await self.act('net.http_client.stream.next', hanging['talon'])
        self.assertEqual(first['data'], b'12345')
        waiting = asyncio.ensure_future(self.act('net.http_client.stream.next', hanging['talon']))
        await asyncio.sleep(0.2)
        await self.act('net.http_client.stream.finish', hanging['talon'])
        with self.assertRaises(OSError):
            await asyncio.wait_for(waiting, DEADLINE)
        release.set()


class ChromeVersionTest(ChromeCase):
    async def test_public_function_gives_the_profile_version(self):
        with as_module('consumer'):
            functions = {item.name: item for item in self.kernel.modules.kernel_get_module_public_functions_atomic(
                'net')}
        self.assertIn('net_chrome_version', functions)
        from modules.net.public.api import net_chrome_version
        self.assertEqual(net_chrome_version(), 156)
