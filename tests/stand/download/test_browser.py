# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд «скачивание как браузер» (решения владельца 07.11 и 09.11; ТЗ `TZ_download_browser_like_2026-11-09`):
заголовки профиля Chrome на месте и в порядке профиля, `Sec-Fetch-Site` по цепочке переадресаций, язык (настройка,
аргумент, готовое значение), `Referer` (аргумент; переадресация его не меняет), куки (кука первым ответом нужна на
переадресации и на следующем заходе; чужому сайту не уходит; `Max-Age=0` стирает; `Secure` — только по https),
докачка и сведения просят тело как есть, страница проверки на робота — честный отказ только у кодов ошибки.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from tests.stand.download._support import URL, DownloadStandCase

PAGE = 'https://example.test/page'
PROFILE_ORDER = ['sec-ch-ua', 'sec-ch-ua-mobile', 'sec-ch-ua-platform', 'Upgrade-Insecure-Requests', 'User-Agent',
                 'Accept', 'Sec-Fetch-Site', 'Sec-Fetch-Mode', 'Sec-Fetch-User', 'Sec-Fetch-Dest', 'Referer',
                 'Accept-Encoding', 'Accept-Language', 'Cookie']


class BrowserCase(DownloadStandCase):
    def gets(self, url=None):
        return [headers for method, address, headers in self.net.LOG
                if method == 'GET' and (url is None or address == url)]

    async def inline(self, url=URL, **arguments):
        return await self.call('download_inline', url=url, compress='false', **arguments)


class HeadersTest(BrowserCase):
    async def test_profile_headers_in_order(self):
        self.serve(data=b'hello', type='text/plain')
        await self.inline()
        headers = self.gets()[0]
        names = list(headers)
        self.assertEqual(names, [name for name in PROFILE_ORDER if name in headers], 'порядок профиля')
        self.assertNotIn('Cookie', headers, 'кук нет — заголовка нет')
        self.assertNotIn('Referer', headers, 'адрес «набран руками» — без Referer')
        self.assertIn('Chrome/156.0.0.0', headers['User-Agent'], 'версия — от соединения net')
        self.assertNotIn('download', headers['User-Agent'].lower(), 'клиент себя не называет')
        self.assertEqual(headers['sec-ch-ua'], '"Not:A-Brand";v="8", "Chromium";v="156", "Google Chrome";v="156"')
        self.assertEqual(headers['Sec-Fetch-Site'], 'none')
        self.assertEqual((headers['Sec-Fetch-Mode'], headers['Sec-Fetch-Dest']), ('navigate', 'document'))
        self.assertEqual(headers['Accept-Encoding'], 'gzip, deflate, br')
        self.assertEqual(self.net.WIRES, ['chrome'], 'скачивание ходит соединением «как Chrome» (настройка)')
        self.assert_no_warnings(self.kernel)

    async def test_profile_follows_the_machine_and_the_setting(self):
        self.serve(data=b'x', type='text/plain')
        self.state.SETTINGS.browser.profile = 'chrome_macos'
        await self.inline()
        self.assertEqual(self.gets()[0]['sec-ch-ua-platform'], '"macOS"')
        self.assertIn('Macintosh', self.gets()[0]['User-Agent'])
        self.net.CHROME_VERSION[0] = 157                  # net обновил профиль соединения — заголовки следом
        self.state.SETTINGS.browser.connection = 'stdlib'
        await self.inline()
        self.assertIn('Chrome/157.0.0.0', self.gets()[1]['User-Agent'])
        self.assertEqual(self.gets()[1]['sec-ch-ua'],
                         '"Not-A.Brand";v="99", "Google Chrome";v="157", "Chromium";v="157"', 'марки — по версии')
        self.assertEqual(self.net.WIRES[-1], 'stdlib')

    def test_sec_ch_ua_is_built_like_chromium_for_any_version(self):
        """Марка-обманка и порядок марок — по основной версии (сверено с заголовками настоящего Chrome)."""
        from modules.download.browser import sec_ch_ua
        self.assertEqual(sec_ch_ua(120), '"Not_A Brand";v="8", "Chromium";v="120", "Google Chrome";v="120"')
        self.assertEqual(sec_ch_ua(124), '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"')
        self.assertEqual(sec_ch_ua(131), '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"')
        self.assertEqual(sec_ch_ua(156), '"Not:A-Brand";v="8", "Chromium";v="156", "Google Chrome";v="156"')

    async def test_sec_fetch_site_along_redirects_and_referer_stays(self):
        self.serve('https://example.test/a', redirect='https://example.test/b')
        self.serve('https://example.test/b', redirect='https://www.example.test/c')
        self.serve('https://www.example.test/c', redirect='https://other.test/d')
        self.serve('https://other.test/d', data=b'end', type='text/plain')
        await self.inline('https://example.test/a', referer=PAGE)
        sites = [headers['Sec-Fetch-Site'] for headers in self.gets()]
        self.assertEqual(sites, ['none', 'same-origin', 'same-site', 'cross-site'])
        self.assertEqual({headers.get('Referer') for headers in self.gets()}, {PAGE},
                         'переадресация Referer не меняет (как браузер)')

    async def test_bad_referer_is_refused(self):
        outcome = await self.inline(referer='file:///etc/passwd')
        self.assertIn('referer', outcome.text)
        self.assertEqual(self.gets(), [], 'запроса не было')


class LanguageTest(BrowserCase):
    async def test_language_setting_argument_and_ready_value(self):
        self.serve(data=b'x', type='text/plain')
        settings = self.state.SETTINGS.browser
        settings.language = 'ru'
        await self.inline()
        settings.language = 'system'
        await self.inline(language='de')
        await self.inline(language='en-GB')
        await self.inline(language='fr-CA,fr;q=0.9')
        values = [headers['Accept-Language'] for headers in self.gets()]
        self.assertEqual(values, ['ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7', 'de-DE,de;q=0.9,en-US;q=0.8,en;q=0.7',
                                  'en-GB,en;q=0.9', 'fr-CA,fr;q=0.9'])

    async def test_system_language_is_the_default(self):
        self.serve(data=b'x', type='text/plain')
        await self.inline()
        self.assertEqual(self.gets()[0]['Accept-Language'], 'en-US,en;q=0.9', 'язык стенда — английский')

    async def test_bad_language_is_refused(self):
        outcome = await self.inline(language='ru\r\nX-Evil: 1')
        self.assertIn('language', outcome.text)
        self.assertEqual(self.gets(), [])


class CookiesTest(BrowserCase):
    async def test_cookie_from_the_first_answer_is_needed_on_the_redirect(self):
        self.serve('https://example.test/a', redirect='https://example.test/b',
                   headers={'set-cookie': 'pass=1; Path=/'})
        self.serve('https://example.test/b', data=b'inside', type='text/plain', need_cookie='pass=1')
        outcome = await self.inline('https://example.test/a')
        self.assertNotIn('403', outcome.text, outcome.text)
        self.assertEqual(self.gets('https://example.test/b')[0]['Cookie'], 'pass=1')

    async def test_cookie_lives_between_calls_and_stays_on_its_site(self):
        self.serve('https://example.test/a', data=b'a', type='text/plain',
                   headers={'set-cookie': 'id=7; Domain=example.test; Path=/\nlocal=1'})
        self.serve('https://www.example.test/x', data=b'x', type='text/plain')
        self.serve('https://example.test/deep/y', data=b'y', type='text/plain')
        self.serve('https://other.test/z', data=b'z', type='text/plain')
        await self.inline('https://example.test/a')
        await self.inline('https://www.example.test/x')
        await self.inline('https://example.test/deep/y')
        await self.inline('https://other.test/z')
        self.assertEqual(self.gets('https://www.example.test/x')[0].get('Cookie'), 'id=7', 'Domain — и поддоменам')
        self.assertEqual(self.gets('https://example.test/deep/y')[0].get('Cookie'), 'id=7; local=1',
                         'без Domain — только этому хосту; путь по умолчанию — «/»')
        self.assertNotIn('Cookie', self.gets('https://other.test/z')[0], 'чужому сайту не уходит')

    async def test_max_age_zero_erases_and_secure_needs_https(self):
        self.serve('https://example.test/set', data=b's', type='text/plain', headers={'set-cookie': 'a=1\nb=2; Secure'})
        self.serve('https://example.test/erase', data=b'e', type='text/plain', headers={'set-cookie': 'a=; Max-Age=0'})
        self.serve('http://example.test/plain', data=b'p', type='text/plain')
        self.serve('https://example.test/after', data=b'q', type='text/plain')
        for url in ('https://example.test/set', 'http://example.test/plain', 'https://example.test/erase',
                    'https://example.test/after'):
            await self.inline(url)
        self.assertEqual(self.gets('http://example.test/plain')[0].get('Cookie'), 'a=1', 'Secure — не по http')
        self.assertEqual(self.gets('https://example.test/after')[0].get('Cookie'), 'b=2', 'Max-Age=0 стёр «a»')

    async def test_foreign_domain_and_top_level_domain_are_rejected(self):
        self.serve('https://example.test/a', data=b'a', type='text/plain',
                   headers={'set-cookie': 'x=1; Domain=other.test\ny=2; Domain=test'})
        self.serve('https://other.test/b', data=b'b', type='text/plain')
        self.serve('https://example.test/c', data=b'c', type='text/plain')
        for url in ('https://example.test/a', 'https://other.test/b', 'https://example.test/c'):
            await self.inline(url)
        self.assertNotIn('Cookie', self.gets('https://other.test/b')[0])
        self.assertNotIn('Cookie', self.gets('https://example.test/c')[0])

    async def test_caps_evict_the_oldest(self):
        self.state.SETTINGS.cookies.max_per_domain = 2
        self.serve('https://example.test/a', data=b'a', type='text/plain', headers={'set-cookie': 'c1=1\nc2=2\nc3=3'})
        self.serve('https://example.test/b', data=b'b', type='text/plain')
        await self.inline('https://example.test/a')
        await self.inline('https://example.test/b')
        self.assertEqual(self.gets('https://example.test/b')[0].get('Cookie'), 'c2=2; c3=3')


class AsIsTest(BrowserCase):
    async def test_resume_and_info_ask_for_the_body_as_is(self):
        data = bytes(range(256)) * 40
        self.serve(data=data, type='application/octet-stream', piece=1000)
        self.write(data[:3000], 'r.bin.download')
        await self.call('download', url=URL, path='r.bin')
        self.assertEqual(self.read('r.bin'), data)
        ranged = [headers for headers in self.gets() if 'Range' in headers]
        self.assertTrue(ranged)
        self.assertEqual(ranged[0]['Accept-Encoding'], 'identity', 'докачка — в байтах файла (как Chrome)')
        self.assertEqual(list(ranged[0])[-1], 'Range', 'служебное — после профиля')
        await self.call('get_info', url=URL)
        heads = [headers for method, _url, headers in self.net.LOG if method == 'HEAD']
        self.assertEqual(heads[-1]['Accept-Encoding'], 'identity', 'размер — несжатого файла')


class ProtectionTest(BrowserCase):
    async def test_cloudflare_challenge_is_an_honest_refusal(self):
        self.serve(status=403, type='text/html', data=b'<html><title>Just a moment...</title>challenge-platform',
                   headers={'cf-mitigated': 'challenge', 'server': 'cloudflare'})
        outcome = await self.inline()
        self.assertIn('robot check', outcome.text)
        self.assertIn('Cloudflare', outcome.text)
        self.assertIn('403', outcome.text)

    async def test_vendor_by_body_alone(self):
        self.serve(status=401, data=b'<script src="https://geo.captcha-delivery.com/x.js"></script>')
        outcome = await self.inline()
        self.assertIn('DataDome', outcome.text)

    async def test_plain_403_stays_a_status(self):
        self.serve(status=403, data=b'<html>Forbidden</html>')
        outcome = await self.inline()
        self.assertNotIn('robot', outcome.text)
        self.assertIn('403', outcome.text)

    async def test_captcha_word_on_a_normal_page_is_content(self):
        self.serve(data=b'<html>hcaptcha.com in the page code</html>', type='text/plain')
        outcome = await self.inline()
        self.assertNotIn('robot', outcome.text)

    async def test_file_download_and_info_refuse_by_headers(self):
        self.serve(status=403, headers={'x-datadome': 'protected'})
        outcome = await self.call('download', url=URL)
        self.assertIn('DataDome', outcome.text, outcome.text)
        info = await self.call('get_info', url=URL)
        self.assertIn('DataDome', info.text, info.text)
