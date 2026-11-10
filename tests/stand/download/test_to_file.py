# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд `download` (ТЗ §4): скачивание с нуля, имя от сервера, докачка 206 по размеру `.download`, сервер без Range
(200 — заново), хвост не сросся, файл уже докачан (416), переадресации и их потолок, переход не на http(s), политика
замены (`skip` / `overwrite` / `if_newer` / `if_differs` с хешем), прогресс — одно перезаписываемое сообщение с
`tool_state=true`, обрыв посреди — честный текст и докачка повторным вызовом, пауза мира и смерть соединения за ней,
снимок посреди качания → продолжение по размеру файла.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import hashlib
import os

from kernel.entities.meta import AREA_SEMILOCAL
from tests._support.frames import as_module
from tests.stand.download._support import URL, DownloadStandCase, brotli_stored

DATA = bytes(range(256)) * 4         # 1024 байт
RESUMED = 'download.resumed'
RETRY = 'download.integrity_retry'


def _tool_state(message):
    return [value for key, value in message.meta if key.name == 'tool_state' and key.area == AREA_SEMILOCAL
            and key.owner == 'download']


class FreshTest(DownloadStandCase):
    async def test_downloads_to_the_named_path(self):
        self.serve(data=DATA, type='application/octet-stream', piece=100)
        os.makedirs(self.path('out'))
        outcome = await self.call('download', url=URL, path='out/x.bin')
        self.assertIn('downloaded', outcome.text, outcome.text)
        self.assertEqual(self.read('out', 'x.bin'), DATA)
        self.assertFalse(os.path.exists(self.path('out', 'x.bin.download')))
        self.assertEqual(self.requests('GET')[0][2].get('Accept-Encoding'), 'gzip, deflate, br')
        source = [value for key, value in outcome.message.meta.pairs() if key.name == 'source']
        self.assertEqual(source, [URL])
        self.assert_no_warnings(self.kernel)

    async def test_compressed_body_is_unpacked_like_a_browser(self):
        import gzip
        page = b'<html>' + b'x' * 5000
        self.serve(data=gzip.compress(page), type='text/html', headers={'content-encoding': 'gzip'}, piece=100)
        outcome = await self.call('download', url=URL, path='page.html')
        self.assertEqual(self.read('page.html'), page, 'файл — распакованный, как сохранил бы браузер')
        self.assertNotIn('compressed', outcome.text, outcome.text)
        self.assert_no_warnings(self.kernel)

    async def test_gz_file_with_gzip_transfer_stays_packed(self):
        import gzip
        packed = gzip.compress(b'tar bytes' * 100)
        url = self.serve('https://example.test/files/a.tar.gz', data=packed, type='application/gzip',
                         headers={'content-encoding': 'gzip'}, piece=100)
        outcome = await self.call('download', url=url, path='a.tar.gz')
        self.assertEqual(self.read('a.tar.gz'), packed, 'сжатый файл не распаковывается (правило браузеров)')
        self.assertIn('compressed (gzip)', outcome.text, outcome.text)

    async def test_unrequested_encoding_is_saved_as_sent(self):
        self.serve(data=b'\x01\x02\x03zstd-ish', type='text/html', headers={'content-encoding': 'zstd'}, piece=100)
        outcome = await self.call('download', url=URL, path='page.html')
        self.assertEqual(self.read('page.html'), b'\x01\x02\x03zstd-ish')
        self.assertIn('compressed (zstd)', outcome.text, outcome.text)

    async def test_brotli_page_is_saved_unpacked(self):
        page = b'<!doctype html><title>br</title>' + b'word ' * 50000
        self.serve(data=brotli_stored(page), type='text/html', headers={'content-encoding': 'br'}, piece=7000)
        await self.call('download', url=URL, path='page.html')
        self.assertEqual(self.read('page.html'), page)

    async def test_name_from_content_disposition_or_the_link(self):
        self.serve(data=b'abc', headers={'content-disposition': 'attachment; filename="good name.txt"'})
        outcome = await self.call('download', url=URL)
        self.assertIn('good name.txt', outcome.text)
        self.assertEqual(self.read('good name.txt'), b'abc')
        other = self.serve('https://example.test/a/b/plain%20file.csv?x=1', data=b'1,2')
        await self.call('download', url=other)
        self.assertEqual(self.read('plain file.csv'), b'1,2')

    async def test_folder_path_takes_the_server_name(self):
        os.makedirs(self.path('inbox'))
        self.serve(data=b'hello')
        await self.call('download', url=URL, path='inbox')
        self.assertEqual(self.read('inbox', 'report.bin'), b'hello')

    async def test_progress_is_one_rewritten_state_message(self):
        self.serve(data=DATA, piece=64)
        outcome = await self.call('download', url=URL, path='p.bin')
        states = [message for message in outcome.feed if _tool_state(message)]
        self.assertEqual(len(states), 1, 'одно сообщение состояния')
        text = ''.join(chunk.text for chunk in states[0].chunks)
        self.assertIn('100%', text)
        self.assertIn('target: ', text)

    async def test_bad_link_and_bad_policy_are_text(self):
        self.assertIn('http://', (await self.call('download', url='ftp://x/y')).text)
        self.serve(data=b'x')
        self.assertIn('replace_policy', (await self.call('download', url=URL, replace_policy='never')).text)

    async def test_server_error_is_text(self):
        self.serve(status=404)
        outcome = await self.call('download', url=URL, path='e.bin')
        self.assertIn('404', outcome.text)
        self.assertFalse(os.path.exists(self.path('e.bin')))

    async def test_empty_answer_is_not_saved_by_default(self):
        self.serve(data=b'')
        outcome = await self.call('download', url=URL, path='z.bin')
        self.assertIn('0 bytes', outcome.text)
        self.assertFalse(os.path.exists(self.path('z.bin')))


class RedirectTest(DownloadStandCase):
    async def test_redirects_are_followed_relative_and_absolute(self):
        self.serve('https://example.test/start', redirect='/middle')
        self.serve('https://example.test/middle', redirect='https://cdn.example.test/final.bin', redirect_status=307)
        self.serve('https://cdn.example.test/final.bin', data=b'final')
        outcome = await self.call('download', url='https://example.test/start', path='r.bin')
        self.assertIn('downloaded', outcome.text, outcome.text)
        self.assertEqual(self.read('r.bin'), b'final')

    async def test_redirect_ceiling(self):
        self.state.SETTINGS.http.max_redirects = 2
        for index in range(5):
            self.serve(f'https://example.test/{index}', redirect=f'/{index + 1}')
        outcome = await self.call('download', url='https://example.test/0', path='loop.bin')
        self.assertIn('more than 2 redirects', outcome.text)
        self.assertEqual(len(self.requests('GET')), 3)

    async def test_redirect_to_another_scheme_is_refused(self):
        self.serve(redirect='file:///etc/passwd')
        outcome = await self.call('download', url=URL, path='s.bin')
        self.assertIn('not to http(s)', outcome.text)


class ResumeTest(DownloadStandCase):
    async def test_resume_from_the_size_on_disk(self):
        self.write(DATA[:300], 'big.bin.download')
        self.serve(data=DATA, piece=128)
        outcome = await self.call('download', url=URL, path='big.bin')
        self.assertEqual(self.read('big.bin'), DATA)
        self.assertEqual(self.requests('GET')[0][2].get('Range'), 'bytes=300-')
        self.assertIn('resumed from 300', outcome.text)
        self.assertEqual(len(self.notifications(self.kernel, RESUMED)), 1)
        self.assert_no_warnings(self.kernel)

    async def test_server_without_range_downloads_anew(self):
        self.write(b'garbage', 'big.bin.download')
        self.serve(data=DATA, ranges=False)
        outcome = await self.call('download', url=URL, path='big.bin')
        self.assertEqual(self.read('big.bin'), DATA)
        self.assertIn('anew', outcome.text)
        self.assertEqual(len(self.notifications(self.kernel, RETRY)), 1)

    async def test_wrong_content_range_start_downloads_anew(self):
        self.write(DATA[:10], 'big.bin.download')
        self.serve(data=DATA, wrong_start=True)
        outcome = await self.call('download', url=URL, path='big.bin')
        self.assertEqual(self.read('big.bin'), DATA)
        self.assertIn('anew', outcome.text)
        self.assertEqual([item[2].get('Range') for item in self.requests('GET')], ['bytes=10-', None])

    async def test_already_complete_tail_is_renamed(self):
        self.write(DATA, 'big.bin.download')
        self.serve(data=DATA)
        outcome = await self.call('download', url=URL, path='big.bin')
        self.assertIn('already complete', outcome.text)
        self.assertEqual(self.read('big.bin'), DATA)

    async def test_break_in_the_middle_is_text_and_a_second_call_resumes(self):
        self.state.SETTINGS.file.write_buffer_bytes = 4096
        self.serve(data=DATA, piece=100, fail_at=500)
        outcome = await self.call('download', url=URL, path='cut.bin')
        self.assertIn('interrupted', outcome.text)
        on_disk = os.path.getsize(self.path('cut.bin.download'))
        self.assertEqual(on_disk, 500)
        outcome = await self.call('download', url=URL, path='cut.bin')
        self.assertIn('resumed from 500', outcome.text)
        self.assertEqual(self.read('cut.bin'), DATA)


class PolicyTest(DownloadStandCase):
    async def test_skip_and_overwrite(self):
        self.write(b'old', 'f.bin')
        self.serve(data=b'new content')
        outcome = await self.call('download', url=URL, path='f.bin', replace_policy='skip')
        self.assertIn('already exists', outcome.text)
        self.assertEqual(self.read('f.bin'), b'old')
        await self.call('download', url=URL, path='f.bin', replace_policy='overwrite')
        self.assertEqual(self.read('f.bin'), b'new content')

    async def test_if_differs_by_size_and_by_hash(self):
        self.write(b'old', 'f.bin')
        self.serve(data=b'new content')
        await self.call('download', url=URL, path='f.bin')                  # умолчание — if_differs
        self.assertEqual(self.read('f.bin'), b'new content')
        same = b'same size!!'
        digest = self.kernel.kernel_encode_base_non_atomic(hashlib.sha256(same).digest(), 'base64')
        self.serve(data=same, headers={'repr-digest': f'sha-256=:{digest}:'})
        self.write(same, 'f.bin')
        outcome = await self.call('download', url=URL, path='f.bin')
        self.assertIn('the server has the same one', outcome.text)
        self.assertEqual(len(self.requests('GET')), 1, 'одинаковый — не качался')
        self.write(b'other size!', 'f.bin')
        await self.call('download', url=URL, path='f.bin')
        self.assertEqual(self.read('f.bin'), same)

    async def test_if_newer_by_last_modified(self):
        self.write(b'local', 'f.bin')
        self.serve(data=b'remote', headers={'last-modified': 'Mon, 01 Jan 2001 00:00:00 GMT'})
        outcome = await self.call('download', url=URL, path='f.bin', replace_policy='if_newer')
        self.assertIn('no newer one', outcome.text)
        self.serve(data=b'remote', headers={'last-modified': 'Fri, 01 Jan 2100 00:00:00 GMT'})
        await self.call('download', url=URL, path='f.bin', replace_policy='if_newer')
        self.assertEqual(self.read('f.bin'), b'remote')


class PauseAndSnapshotTest(DownloadStandCase):
    async def test_connection_dead_after_pause_resumes_from_disk(self):
        self.state.SETTINGS.file.write_buffer_bytes = 4096
        self.serve(data=DATA, piece=100, hold_at=300)
        activity = self.start('download', url=URL, path='p.bin')
        await self.wait_for(lambda: self.net.HELD)
        with as_module('tester'):
            self.kernel.globals.kernel_pause_world_atomic()
        self.net.SERVER[URL]['fail_next'] = True
        self.net.release()
        await self.wait_for(lambda: os.path.exists(self.path('p.bin.download'))
                            and os.path.getsize(self.path('p.bin.download')) == 400)
        with as_module('tester'):
            self.kernel.globals.kernel_resume_world_atomic()
        outcome = await self.finished(activity)
        self.assertEqual(self.read('p.bin'), DATA, outcome.text)
        self.assertEqual([item[2].get('Range') for item in self.requests('GET')], [None, 'bytes=400-'])

    async def test_snapshot_in_the_middle_continues_by_the_file_size(self):
        self.state.SETTINGS.file.write_buffer_bytes = 4096
        self.serve(data=DATA, piece=100, hold_at=300)
        activity = self.start('download', url=URL)
        await self.wait_for(lambda: self.net.HELD)
        frame = self.snapshot_i(self.kernel)
        outcome = await self.load_world(self.kernel, frame)
        self.assertEqual(outcome.bodies, 1)
        self.net.release()
        result = await self.finished(activity)
        self.assertEqual(self.read('report.bin'), DATA, result.text)
        self.assertEqual([item[2].get('Range') for item in self.requests('GET')], [None, 'bytes=300-'],
                         'воскрешённое тело докачало с размера хвоста на диске')
        self.assert_no_warnings(self.kernel)
        states = [message for message in result.feed if _tool_state(message)]
        self.assertEqual(len(states), 1, 'продолжение пишет в то же сообщение состояния')


class InfoTest(DownloadStandCase):
    async def test_get_info_and_the_five(self):
        self.serve(data=DATA, type='application/pdf', headers={
            'last-modified': 'Mon, 01 Jan 2001 00:00:00 GMT', 'etag': '"v1"',
            'content-md5': self.kernel.kernel_encode_base_non_atomic(hashlib.md5(DATA).digest(), 'base64')})
        text = (await self.call('get_info', url=URL)).text
        for part in ('size: 1024', 'application/pdf', '2001-01-01', '"v1"', hashlib.md5(DATA).hexdigest(),
                     'resume: yes'):
            self.assertIn(part, text)
        self.assertIn('1024', (await self.call('get_size', url=URL)).text)
        self.assertIn('application/pdf', (await self.call('get_type', url=URL)).text)
        self.assertIn('2001-01-01', (await self.call('get_change_date', url=URL)).text)
        self.assertIn(hashlib.md5(DATA).hexdigest(), (await self.call('get_hash', url=URL)).text)
        self.assertIn('HTTP has none', (await self.call('get_creation_date', url=URL)).text)
        self.assertEqual(len(self.requests('GET')), 0, 'сведения — HEAD, тело не качается')

    async def test_server_without_head_answers_by_one_byte_range(self):
        self.serve(data=DATA, head_status=405)
        self.assertIn('1024', (await self.call('get_size', url=URL)).text)
        self.assertEqual(self.requests('GET')[0][2].get('Range'), 'bytes=0-0')

    async def test_not_reported_is_honest_text(self):
        self.serve(data=b'x')
        self.assertIn('does not report a hash', (await self.call('get_hash', url=URL)).text)
        self.assertIn('modification date', (await self.call('get_change_date', url=URL)).text)

