# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд `download_inline` (ТЗ §2.3, §4): текст и байты по `Content-Type`, плашки внешнего источника, буфер
дописывания (дописываний меньше, чем порций сети), прогресс — вставками предпоследним, результат — последнее сообщение,
слияние бинарных кусков в один чанк, обрезка с плашкой, сжатие аргументом `compress` (`false` / `only_local` / `true`),
сжатие исчезло между проверками, сжатие не удалось, рестарт с очисткой после снимка.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.activities.manager import APPEND_CHUNK
from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.meta import AREA_SEMILOCAL
from tests.stand.download._support import URL, DownloadStandCase

TEXT = 'Привет, мир! Hello, world!\n' * 40
BINARY = bytes(range(256)) * 8          # 2048 байт
VANISHED = 'download.compress_vanished'


def _texts(message):
    return [chunk.text for chunk in message.chunks if isinstance(chunk, TextChunk)]


def _is_result(message):
    return any(key.name == 'tool_state' and key.area == AREA_SEMILOCAL and key.owner == 'download' and value is True
               for key, value in message.meta)


class InlineCase(DownloadStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.appends = []
        self.subscribe(self.kernel, APPEND_CHUNK[1], lambda payload: self.appends.append(payload),
                       module='stand-appends')

    async def inline(self, **arguments):
        outcome = await self.call('download_inline', url=URL, **arguments)
        self.assertTrue(outcome.feed, outcome.text)
        result = outcome.feed[-1]
        self.assertTrue(_is_result(result), f'последнее сообщение — результат: {outcome.text}')
        return outcome, result

    @staticmethod
    async def body(chunk):
        return bytes(await chunk.read_all_async())


class TextAndBytesTest(InlineCase):
    async def test_text_with_planks_and_source(self):
        self.serve(data=TEXT.encode('utf-8'), type='text/plain; charset=utf-8', piece=50)
        outcome, result = await self.inline(compress='false', context='greeting check')
        texts = _texts(result)
        self.assertEqual(len(result.chunks), 3, 'плашка, содержимое одним чанком, плашка')
        self.assertIn('external source', texts[0])
        self.assertIn(URL, texts[0])
        self.assertIn('greeting check', texts[0])
        self.assertEqual(texts[1], TEXT)
        self.assertIn('end of the content', texts[2])
        source = [value for key, value in result.meta if key.name == 'source']
        self.assertEqual(source, [URL])
        self.assertEqual(self.compress.CALLS, [], 'compress=false — не жмётся')
        self.assert_no_warnings(self.kernel)

    async def test_text_without_charset_is_detected(self):
        self.serve(data=TEXT.encode('utf-8'), type='text/html', piece=64)
        _, result = await self.inline(compress='false')
        self.assertEqual(_texts(result)[1], TEXT)
        self.assertEqual(result.chunks[1].type_hint, 'text/html')

    async def test_binary_pieces_merge_into_one_chunk(self):
        self.state.SETTINGS.inline.max_bytes_no_compress = 100000
        self.state.SETTINGS.inline.flush_bytes = 500
        self.state.SETTINGS.inline.flush_seconds = 3600
        self.serve(data=BINARY, type='application/octet-stream', piece=100)
        _, result = await self.inline(compress='false')
        binary = [chunk for chunk in result.chunks if isinstance(chunk, BinaryChunk)]
        self.assertEqual(len(binary), 1, 'куски слиты в один чанк')
        self.assertEqual(await self.body(binary[0]), BINARY)
        self.assertEqual(binary[0].type_hint, 'application/octet-stream')

    async def test_buffer_makes_appends_rare(self):
        self.state.SETTINGS.inline.max_bytes_no_compress = 100000
        self.state.SETTINGS.inline.flush_bytes = 500
        self.state.SETTINGS.inline.flush_seconds = 3600
        self.serve(data=BINARY, type='application/octet-stream', piece=100)
        await self.inline(compress='false')
        # 21 порция сети по 100 байт: первая рождает результат, дальше — по накоплению 500 байт.
        self.assertTrue(2 <= len(self.appends) <= 4, len(self.appends))

    async def test_progress_is_inserted_before_the_result(self):
        self.serve(data=BINARY, type='application/octet-stream', piece=256)
        self.state.SETTINGS.inline.max_bytes_no_compress = 100000
        outcome, result = await self.inline(compress='false')
        texts = [''.join(_texts(message)) for message in outcome.feed[:-1]]
        progress = [text for text in texts if text.startswith('downloaded ')]
        self.assertGreater(len(progress), 2, texts)
        self.assertTrue(any(text.startswith('download finished: 2048') for text in texts), texts)
        self.assertEqual(len([message for message in outcome.feed if _is_result(message)]), 1)

    async def test_server_error_is_text(self):
        self.serve(status=500)
        outcome = await self.call('download_inline', url=URL)
        self.assertIn('500', outcome.text)


class LimitsAndCompressionTest(InlineCase):
    async def test_false_cuts_with_a_plank(self):
        data = b'a' * 20000
        self.serve(data=data, type='text/plain', piece=4096)
        _, result = await self.inline(compress='false')
        texts = _texts(result)
        self.assertEqual(len(texts[1]), 16384)
        self.assertTrue(any('threshold of 16384 bytes' in text for text in texts), texts)
        self.assertEqual(self.compress.CALLS, [])

    async def test_max_bytes_argument_narrows(self):
        self.serve(data=b'b' * 5000, type='text/plain', piece=1000)
        _, result = await self.inline(compress='false', max_bytes='1000')
        self.assertEqual(len(_texts(result)[1]), 1000)

    async def test_true_compresses_with_context(self):
        data = b'c' * 50000
        self.serve(data=data, type='text/plain', piece=8192)
        _, result = await self.inline(compress='true', context='find the totals')
        self.assertEqual(len(self.compress.CALLS), 1)
        call = self.compress.CALLS[0]
        self.assertEqual(call['size'], 50000, 'жмётся всё скачанное, не только порог без сжатия')
        self.assertIn('find the totals', call['meta']['result_prompt'])
        self.assertIsNone(call['selector'])
        self.assertIn('COMPRESSED 50000 bytes', _texts(result))

    async def test_only_local_picks_a_local_provider(self):
        self.inference.PROVIDERS[:] = [{'name': 'cloudy', 'placement': 'cloud', 'default': True},
                                       {'name': 'home', 'placement': 'local', 'default': False}]
        self.serve(data=b'd' * 30000, type='text/plain', piece=8192)
        await self.inline(compress='only_local')
        self.assertEqual(self.compress.CALLS[0]['selector'], {'provider': 'home'})

    async def test_only_local_without_local_model_cuts(self):
        self.inference.PROVIDERS[:] = [{'name': 'cloudy', 'placement': 'cloud', 'default': True}]
        self.serve(data=b'e' * 30000, type='text/plain', piece=8192)
        _, result = await self.inline(compress='only_local')
        self.assertEqual(self.compress.CALLS, [])
        texts = _texts(result)
        self.assertEqual(len(texts[1]), 16384)
        self.assertTrue(any('no local model' in text for text in texts), texts)

    async def test_compression_failure_cuts(self):
        self.compress.SUCCESS[0] = False
        self.serve(data=b'f' * 30000, type='text/plain', piece=8192)
        _, result = await self.inline(compress='true')
        texts = _texts(result)
        self.assertEqual(len(texts[1]), 16384)
        self.assertTrue(any('compression did not succeed' in text for text in texts), texts)

    async def test_compression_vanished_between_checks(self):
        self.serve(data=b'g' * 30000, type='text/plain', piece=4096, hold_at=8192)
        activity = self.start('download_inline', url=URL, compress='true')
        await self.wait_for(lambda: self.net.HELD)
        self.compress.drop()
        self.net.release()
        outcome = await self.finished(activity)
        texts = _texts(outcome.feed[-1])
        self.assertEqual(len(texts[1]), 16384)
        self.assertTrue(any('compression module became unavailable' in text for text in texts), texts)
        self.assertEqual(len(self.notifications(self.kernel, VANISHED)), 1)
        self.assert_no_warnings(self.kernel, allowed=(VANISHED,))

    async def test_without_compression_module_downloads_only_up_to_the_threshold(self):
        self.compress.drop()
        self.serve(data=b'h' * 30000, type='text/plain', piece=4096)
        _, result = await self.inline(compress='true')
        self.assertEqual(len(_texts(result)[1]), 16384)
        self.assertLess(sum(1 for _ in self.requests()), 2)


class RestartTest(InlineCase):
    async def test_snapshot_restarts_with_cleanup(self):
        self.state.SETTINGS.inline.max_bytes_no_compress = 100000
        self.serve(data=BINARY, type='application/octet-stream', piece=256, hold_at=1024)
        activity = self.start('download_inline', url=URL, compress='false')
        await self.wait_for(lambda: self.net.HELD)
        frame = self.snapshot_i(self.kernel)
        loaded = await self.load_world(self.kernel, frame)
        self.assertEqual(loaded.bodies, 1)
        self.net.release()
        outcome = await self.finished(activity)
        results = [message for message in outcome.feed if _is_result(message)]
        self.assertEqual(len(results), 1, 'недокачанный результат прошлой жизни удалён')
        binary = [chunk for chunk in results[0].chunks if isinstance(chunk, BinaryChunk)]
        self.assertEqual(await self.body(binary[0]), BINARY)
        self.assertEqual(len(self.requests('GET')), 2, 'качал заново')
