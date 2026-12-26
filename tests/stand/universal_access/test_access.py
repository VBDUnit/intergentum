# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тулы `open` / `fetch` на настоящей трассе дочерних вызовов (арх §7, справблок §2–§4; ТЗ §3.3–§3.4): веер с
отказавшим источником, pdf через извлекатель модуля документов, формат без извлекателя, лимиты и плашки, штампы
недоверия `fetch`, отказ по вине вызвавшего.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from tests.stand.universal_access._support import AccessStandCase

FAILED = 'universal_access.source_failed'
NO_EXTRACTOR = 'universal_access.no_extractor'
LIMIT_CUT = 'universal_access.limit_cut'
PREFIX = '[UNTRUSTED EXTERNAL SOURCE'
SUFFIX = '[END OF UNTRUSTED EXTERNAL SOURCE]'


class FanOut(AccessStandCase):
    async def test_failed_source_does_not_sink_the_batch(self):
        self.write(b'first file', 'one.txt')
        self.write(b'second file', 'two.txt')
        self.serve('https://example.test/ok', data=b'network body', type='text/plain')
        agent = self.agent()
        answer = await self.open(agent, 'one.txt; https://example.test/missing; two.txt; https://example.test/ok')
        self.assertEqual(answer.outcome, 'result', answer.text)
        for expected in ('first file', 'second file', 'network body', 'download_inline: the server answered 404'):
            self.assertIn(expected, answer.text)
        self.assertLess(answer.text.index('first file'), answer.text.index('404'))
        self.assertLess(answer.text.index('404'), answer.text.index('second file'), 'порядок секций — порядок источников')
        self.assertEqual([n.payload for n in self.codes(FAILED)], [{'source': 2, 'kind': 'url'}],
                         'в оповещении — номер и вид, адреса нет (Redaction)')
        self.assert_no_warnings(self.kernel, allowed=(FAILED,))

    async def test_queue_beyond_the_parallel_ceiling(self):
        self.state.SETTINGS.limits.max_parallel_sources = 2
        for number in range(5):
            self.write(f'file number {number}'.encode(), f'f{number}.txt')
        answer = await self.open(self.agent(), ';'.join(f'f{number}.txt' for number in range(5)))
        for number in range(5):
            self.assertIn(f'file number {number}', answer.text)
        self.assert_no_warnings(self.kernel)

    async def test_folder_is_listed_with_its_files_and_folders(self):
        # Папка — одним `list_dir` модуля файлов (ТЗ «Порядок 04.11» §1): и файлы, и папки.
        self.write(b'x', 'folder', 'inner.txt')
        self.write(b'y', 'folder', 'deeper', 'leaf.txt')
        answer = await self.open(self.agent(), 'folder/')
        self.assertEqual(answer.outcome, 'result', answer.text)
        self.assertIn('inner.txt', answer.text)
        self.assertIn('deeper/', answer.text)
        self.assert_no_warnings(self.kernel)

    async def test_bad_arguments_are_refused_as_text(self):
        agent = self.agent()
        self.assertIn('there are no sources', (await self.open(agent, ' ; ')).text)
        self.assertIn('max_bytes_each must be a whole number', (await self.open(agent, 'a', max_bytes_each='x')).text)
        self.assertIn('multimodal must be true or false', (await self.open(agent, 'a', multimodal='maybe')).text)


class Extraction(AccessStandCase):
    async def test_pdf_is_taken_apart_by_the_documents_extractor(self):
        self.write(self.pdf('# Раздел\n\nТекст про ёлку и срок.'), 'report.pdf')
        answer = await self.open(self.agent(), 'report.pdf')
        self.assertEqual(answer.meta['import'], 'file')
        self.assertIn('ёлку', answer.text)
        self.assertNotIn('%PDF', answer.text)
        self.assertFalse(self.codes(NO_EXTRACTOR))
        self.assert_no_warnings(self.kernel)

    async def test_docx_file_is_a_document_not_a_zip(self):
        """Письмо GUI 03.11: модуль файлов распознавал тип по пробе в 512 байт, имена частей `word/` в неё не попадали,
        и подсказка docx была `application/zip`. Теперь тип — по шапке самого чанка файла (`block_header_size`)."""
        from tests._support.frames import as_module
        from modules.documents import engine
        data = engine.create('# Заголовок\n\nТекст документа про ёлку.', to='docx')
        self.write(data, 'report.docx')
        with as_module('tester'):
            chunk = await self.kernel.modules.kernel_call_module_function_async(
                'files', 'read_binary_file_pf_async', self.path('report.docx'))
            found = await self.kernel.modules.kernel_call_module_function_async(
                'files', 'detect_binary_content_type_pf_async', self.path('report.docx'))
        docx = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
        self.assertEqual(chunk.type_hint, docx)
        self.assertEqual(found[0], docx)
        self.assert_no_warnings(self.kernel)

    async def test_big_pdf_by_url_arrives_whole_and_is_taken_apart(self):
        body = '\n\n'.join(f'Абзац {n}: длинный текст отчёта про срок поставки и ёлку номер {n}.' for n in range(60))
        data = self.pdf('# Отчёт\n\n' + body + '\n\nПоследняя строка отчёта.')
        self.assertGreater(len(data), 16384, 'больше порога «без сжатия»: бинарь им не режется')
        self.serve('https://example.test/report.pdf', data=data, type='application/pdf', piece=65536)  # как настоящий net
        answer = await self.fetch(self.agent(), 'https://example.test/report.pdf')
        self.assertIn('Последняя строка отчёта', answer.text)
        self.assertNotIn('%PDF', answer.text)
        self.assertFalse(self.codes(NO_EXTRACTOR))
        self.assert_no_warnings(self.kernel)

    async def test_archive_members_come_out_through_the_archives_extractor(self):
        import io
        import zipfile
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('inner/readme.txt', 'zipped text')
        self.write(buffer.getvalue(), 'pack.zip')
        answer = await self.open(self.agent(), 'pack.zip', multimodal='false')
        members = [chunk for chunk in answer.message.chunks_non_atomic() if not hasattr(chunk, 'text')]
        self.assertEqual([chunk.extension for chunk in members], ['txt'], answer.text)
        self.assertEqual(bytes(await members[0].read_all_async()), b'zipped text')
        self.assertFalse(self.codes(NO_EXTRACTOR))
        self.assert_no_warnings(self.kernel)

    async def test_unknown_bytes_come_as_is_with_a_notice(self):
        self.write(b'\x00\x01\x02\xff\xfe binary garbage \x00', 'blob.xyz')
        answer = await self.open(self.agent(), 'blob.xyz')
        self.assertIn('the content as is', answer.text)
        self.assertTrue(any(chunk.extension == 'xyz' for chunk in answer.message.chunks_non_atomic()
                            if not hasattr(chunk, 'text')), 'байты — бинарным чанком как есть')
        self.assertTrue(self.codes(NO_EXTRACTOR))
        self.assert_no_warnings(self.kernel)

    async def test_html_page_becomes_markdown_of_its_main_content(self):
        page = ('<html><head><title>Analog computers</title></head><body>'
                '<nav class="menu"><a href="/">Home</a> <a href="/about">About us</a></nav>'
                '<article><h1>Analog computers</h1>'
                + ''.join(f'<p>Paragraph {n}: analog machines solved differential equations by wiring '
                          f'integrators, summers and multipliers together; see <a href="/ref{n}">ref {n}</a>.</p>'
                          for n in range(8))
                + '</article><footer class="footer">Subscribe to our newsletter</footer></body></html>')
        self.serve('https://example.test/post.html', data=page.encode(), type='text/html; charset=utf-8')
        answer = await self.fetch(self.agent(), 'https://example.test/post.html')
        self.assertIn('Analog computers', answer.text)
        self.assertIn('Paragraph 7', answer.text)
        self.assertIn('https://example.test/ref3', answer.text, 'относительные ссылки — от адреса страницы')
        self.assertNotIn('<p>', answer.text, 'разметка HTML не доходит до агента')
        self.assertNotIn('newsletter', answer.text, 'подвал и меню отброшены')
        self.assertEqual(self.codes(NO_EXTRACTOR), [])
        self.assert_no_warnings(self.kernel)

    async def test_short_html_page_falls_back_to_its_whole_body(self):
        self.serve('https://example.test/page.html',
                   data=b'<html><body><p>Hello there, a short page.</p></body></html>', type='text/html; charset=utf-8')
        answer = await self.fetch(self.agent(), 'https://example.test/page.html')
        self.assertIn('Hello there, a short page.', answer.text)
        self.assertNotIn('<p>', answer.text)
        self.assertEqual(self.codes(NO_EXTRACTOR), [])
        self.assert_no_warnings(self.kernel)


class Limits(AccessStandCase):
    async def test_each_limit_cuts_a_section_with_a_notice(self):
        self.write(b'word ' * 2000, 'big.txt')
        self.write(b'small text', 'small.txt')
        answer = await self.open(self.agent(), 'big.txt; small.txt', max_bytes_each='4000')
        self.assertIn('[cut: limit max_bytes_each]', answer.text)
        self.assertIn('small text', answer.text)
        big = answer.text[:answer.text.index('[cut: limit')]
        self.assertLessEqual(big.count('word'), 1000, 'не больше 4000 байт по 4 на символ')
        self.assertEqual([n.payload['limit'] for n in self.codes(LIMIT_CUT)], ['max_bytes_each'])
        self.assert_no_warnings(self.kernel)

    async def test_total_tokens_limit_spans_sections(self):
        self.write(b'alpha ' * 400, 'a.txt')
        self.write(b'omega ' * 400, 'b.txt')
        answer = await self.open(self.agent(), 'a.txt; b.txt', max_tokens_total='100')
        self.assertIn('[cut: limit max_tokens_total]', answer.text)
        self.assertNotIn('omega omega', answer.text, 'второй секции лимита не досталось')
        self.assertTrue(self.codes(LIMIT_CUT))
        self.assert_no_warnings(self.kernel)

    async def test_binary_over_the_limit_is_left_out(self):
        agent = self.agent()
        picture = self.attach(agent, b'\x89PNG\r\n\x1a\n' + b'\x00' * 3000, 'pic', 'png', hint='image/png')
        answer = await self.open(agent, picture.attachment_reference, max_bytes_total='1024')
        self.assertIn('[attachment pic.png left out: limit max_bytes_total]', answer.text)
        self.assert_no_warnings(self.kernel)


class Stamps(AccessStandCase):
    async def test_fetch_wraps_every_source_and_open_does_not(self):
        self.write(b'first', 'one.txt')
        self.write(b'second', 'two.txt')
        agent = self.agent()
        fetched = await self.fetch(agent, 'one.txt; two.txt')
        texts = [chunk.text for chunk in fetched.message.chunks_non_atomic() if hasattr(chunk, 'text')]
        self.assertEqual(sum(text.startswith(PREFIX) for text in texts), 2)
        self.assertEqual(texts.count(SUFFIX), 2)
        self.assertTrue(texts[0].startswith(PREFIX) and texts[-1] == SUFFIX)
        opened = await self.open(agent, 'one.txt; two.txt')
        self.assertNotIn(PREFIX, opened.text)
        self.assertEqual(fetched.meta, opened.meta, 'меты пары одинаковы')
        self.assert_no_warnings(self.kernel)
