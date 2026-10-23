# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд модуля gui, этап Э1 (ТЗ gui §7, §17): маршруты и проверки уровня приложения — страница и файлы фронтенда без
токена (якорь, MIME, ETag/304, заголовки изоляции, большие файлы порциями), `/api/*` под токеном (401, пауза после
отказов — 429, `X-Token` и `?token=`), 405, 413 до конца тела, уход браузера посреди ответа."""
from tests.stand.gui._support import BIG, INDEX, SCRIPT, GuiStandCase


class RoutesCase(GuiStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.activity_id, _ = await self.gui_up(('open_browser', 'false'))
        self.token = self.token_of(self.activity_id)


class StaticTest(RoutesCase):
    async def test_index_without_token_with_isolation_headers(self):
        response = await self.request('GET', '/')
        self.assertEqual((response.status, response.body), (200, INDEX))
        self.assertEqual(response.headers['content-type'], 'text/html; charset=utf-8')
        self.assertEqual((response.headers['cross-origin-opener-policy'],
                          response.headers['cross-origin-embedder-policy']), ('same-origin', 'require-corp'))
        self.assertNotIn('content-length', response.headers, 'длину ставит net')

    async def test_script_mime_and_etag(self):
        response = await self.request('GET', '/static/js/app.js')
        self.assertEqual((response.status, response.body), (200, SCRIPT))
        self.assertEqual(response.headers['content-type'], 'text/javascript; charset=utf-8')
        again = await self.request('GET', '/static/js/app.js', {'If-None-Match': response.headers['etag']})
        self.assertEqual((again.status, again.body), (304, b''))
        self.assertIn('cross-origin-embedder-policy', again.headers)

    async def test_big_file_goes_in_portions(self):
        response = await self.request('GET', '/static/big.bin')
        self.assertEqual((response.status, response.body), (200, BIG))
        self.assertEqual(response.headers['content-type'], 'application/octet-stream')
        self.assertGreater(response.exchange.portions, 1)

    async def test_paths_outside_frontend_are_not_found(self):
        for path in ('/static/../settings.toml', '/static/%2e%2e/main.py', '/static//etc/passwd', '/static/nope.js',
                     '/static/js', '/elsewhere'):
            with self.subTest(path):
                self.assertEqual((await self.request('GET', path)).status, 404)

    async def test_wrong_methods(self):
        response = await self.request('PUT', '/')
        self.assertEqual((response.status, response.headers['allow']), (405, 'GET, POST'))
        response = await self.request('POST', '/static/js/app.js')
        self.assertEqual((response.status, response.headers['allow']), (405, 'GET'))


class ApiTest(RoutesCase):
    async def test_token_by_header_or_query(self):
        self.assertEqual((await self.request('GET', '/api/none', {'X-Token': self.token})).status, 404)
        self.assertEqual((await self.request('GET', f'/api/none?token={self.token}')).status, 404)

    async def test_missing_or_wrong_token(self):
        self.assertEqual((await self.request('GET', '/api/none')).status, 401)

    async def test_failures_pause_the_address_not_others(self):
        attacker = ('10.0.0.9', 40000)
        self.assertEqual((await self.request('GET', '/api/none?token=guess', client=attacker)).status, 401)
        response = await self.request('GET', f'/api/none?token={self.token}', client=attacker)
        self.assertEqual(response.status, 429, 'на время паузы токен с адреса не проверяется вовсе')
        self.assertEqual((await self.request('GET', f'/api/none?token={self.token}')).status, 404, 'другой адрес')
        self.assertTrue(await self.wait_for(lambda: False, 0.6) is False)            # первая пауза — полсекунды
        self.assertEqual((await self.request('GET', f'/api/none?token={self.token}', client=attacker)).status, 404)

    async def test_body_over_limit_is_refused_before_the_end(self):
        limit = self.state.SETTINGS.limits.command_body_max
        parts = [b'x' * (limit // 2), b'x' * (limit // 2), b'x' * 10, b'tail']
        response = await self.request('POST', '/api/command', {'X-Token': self.token}, parts=parts)
        self.assertEqual(response.status, 413)
        self.assertEqual(self.state.SERVERS.try_get(self.activity_id)[1]._requests.size(), 0)

    async def test_body_under_limit_is_read_whole(self):
        response = await self.request('POST', '/api/none', {'X-Token': self.token}, parts=[b'a' * 10, b'b' * 10])
        self.assertEqual(response.status, 404, 'тело дочитано, маршрута нет')

    async def test_browser_leaving_mid_answer_is_quiet(self):
        exchange = self.send('GET', '/static/big.bin')
        exchange.disconnect()
        self.assertEqual((await self.request('GET', '/')).status, 200, 'сервер живёт')
        self.assert_no_warnings(self.kernel)
