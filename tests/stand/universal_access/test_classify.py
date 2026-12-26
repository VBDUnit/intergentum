# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Классификация источника (арх, справблок §1; ТЗ §3.2): таблица форм строки и пачка, где каждый вид решается
настоящими поставщиками — модуль файлов говорит, есть ли путь, вложение ищется в области родословной, домен без схемы
становится адресом, остальное уходит в поиск. Меты ответа — виды через «;» в `import`, адреса — в `source`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from tests._support.chunk_records import recorded_chunk
import importlib

from tests.stand.universal_access._support import AccessStandCase

FAILED = 'universal_access.source_failed'


class FormTable(AccessStandCase):
    def test_form_of_a_source(self):
        classify = importlib.import_module('modules.universal_access.classify')
        cases = (('camera', 'camera'), ('Camera:2', 'camera'), ('https://a.example/x', 'url'), ('HTTP://A.B', 'url'),
                 ('ftp://host/file', 'url'), ('report.pdf', 'path'), ('docs/a.txt', 'path'),
                 ('how to cook pasta', 'path'), ('C:\\data\\x.bin', 'path'), ('cameraman', 'path'))
        for source, kind in cases:
            with self.subTest(source=source):
                self.assertEqual(classify.by_form(source), kind)
        domains = (('example.com', True), ('docs.python.org/3/library/', True), ('a-b.example.org:8080/x?q=1', True),
                   ('report.pdf', True), ('how to cook', False), ('localhost', False), ('x.1', False),
                   ('example.com page', False), ('-bad.example', False))
        for source, expected in domains:
            with self.subTest(domain=source):
                self.assertEqual(classify.looks_like_domain(source), expected)
        paths = (('/etc/x', True), ('./a', True), ('../a', True), ('~/notes.txt', True), ('C:\\data\\x.bin', True),
                 ('D:/x', True), ('docs/a.txt', True), ('a\\b', True), ('example.com/page', False),
                 ('docs.python.org/3/', False), ('how to cook', False), ('report.pdf', False))
        for source, expected in paths:
            with self.subTest(path=source):
                self.assertEqual(classify.looks_like_path(source), expected)
        self.assertEqual(classify.split_sources(' a ; ;b;  '), ['a', 'b'])
        self.assertEqual(classify.basename('x/y\\z.txt'), 'z.txt')


class BatchClassification(AccessStandCase):
    async def test_full_ids_reach_open_and_fetch_without_file_or_search_fallback(self):
        agent = self.agent()
        own = self.attach(agent, b'inline bytes', 'memo', 'txt')
        other = self.attach(self.agent(), b'sibling bytes', 'memo', 'txt')
        self.write(b'workspace bytes', other.attachment_reference)
        for call in (self.open, self.fetch):
            answer = await call(agent, f'attachment id={own.attachment_reference.swapcase()};{other.attachment_reference}')
            self.assertEqual(answer.meta['import'], 'inline;inline')
            self.assertIn('inline bytes', answer.text)
            self.assertIn('unavailable', answer.text)
            self.assertNotIn('workspace bytes', answer.text)
            self.assertNotIn('sibling bytes', answer.text)
        self.assertEqual(len(self.codes(FAILED)), 2)

    async def test_case_colliding_references_fail_only_the_affected_source(self):
        from kernel.entities.identifiers import ChunkId
        from kernel.entities.message import Message
        from tests._support.frames import as_module
        agent = self.agent()
        own = self.attach(agent, b'valid source body', 'valid', 'txt')
        head = ChunkId.generate().value
        with as_module('tester'):
            chunks = tuple(recorded_chunk(self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
                data, extension='txt'), ChunkId(head + '__' + suffix))
                for suffix, data in (('QUFB', b'first'), ('QUFb', b'second')))
            self.kernel.activities.kernel_add_message_atomic(agent, Message(chunks, author=self.root))
        answer = await self.open(agent, f'{chunks[0].id.value}.txt;{own.attachment_reference}')
        self.assertIn('matches multiple attachments', answer.text)
        self.assertIn('valid source body', answer.text)
        self.assertEqual(len(self.codes(FAILED)), 1)

    async def test_every_kind_in_one_batch(self):
        self.write(b'notes body', 'notes.txt')
        self.write(b'inside', 'docs', 'a.txt')
        self.serve('https://example.test/page', data=b'page body', type='text/plain')
        agent = self.agent()
        ref = self.attach(agent, b'memo body', 'memo', 'txt').attachment_reference
        sources = ['notes.txt', 'docs', ref, 'missing/memo.txt', 'example.test/page', 'how to cook pasta',
                   'camera']
        answer = await self.open(agent, ' ; '.join(sources))
        self.assertEqual(answer.outcome, 'result', answer.text)
        self.assertEqual(answer.meta['import'], 'file;directory;inline;file;url;web_search;camera')
        source = answer.meta['source'].split(';')
        self.assertTrue(source[0].endswith('notes.txt') and source[1].endswith('docs'), source)
        self.assertEqual(source[2:], [ref, 'missing/memo.txt', 'https://example.test/page',
                                      'how to cook pasta', 'camera'])
        for expected in ('notes body', 'a.txt', 'memo body', 'page body', 'how to cook pasta result 1',
                         'https://found.example/1', 'camera is not available'):
            self.assertIn(expected, answer.text)
        self.assertEqual(answer.text.count('memo body'), 1, 'по отсутствующему пути имя не подставляется')
        self.assertEqual(len(self.codes(FAILED)), 2, 'отсутствующий путь и камера')
        self.assert_no_warnings(self.kernel, allowed=(FAILED,))


class PathsNeverGoToSearch(AccessStandCase):
    async def test_missing_path_is_not_a_search_query(self):
        """Решение владельца 03.11: путь, которого нет, — «файла нет», а не запрос в поиск (локальное имя не утекает)."""
        answer = await self.open(self.agent(), 'docs/secret_salaries.txt; ~/missing.txt')
        self.assertIn('docs/secret_salaries.txt', answer.text)
        self.assertNotIn('web_search', answer.meta.get('import') or '')
        self.assertEqual(answer.text.count('it looks like a path'), 2)

    def test_open_and_fetch_carry_an_export_mark(self):
        """Решение владельца 03.11: метка вызова — все виды, что тул умеет (счёт с запасом)."""
        for name in ('open', 'fetch'):
            with self.subTest(tool=name):
                tool = self.kernel.tools.kernel_find_tool_atomic(name, False)[0]
                self.assertEqual(tuple(dict(tool.meta)['auto_export_mark']),
                                 ('url', 'web_search', 'file', 'directory', 'inline'))
