# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Классификация источника (арх, справблок §1; ТЗ §3.2): таблица форм строки и пачка, где каждый вид решается
настоящими поставщиками — модуль файлов говорит, есть ли путь, вложение ищется в области родословной, домен без схемы
становится адресом, остальное уходит в поиск. Меты ответа — виды через «;» в `import`, адреса — в `source`.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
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
        self.assertEqual(classify.split_sources(' a ; ;b;  '), ['a', 'b'])
        self.assertEqual(classify.basename('x/y\\z.txt'), 'z.txt')


class BatchClassification(AccessStandCase):
    async def test_every_kind_in_one_batch(self):
        self.write(b'notes body', 'notes.txt')
        self.write(b'inside', 'docs', 'a.txt')
        self.serve('https://example.test/page', data=b'page body', type='text/plain')
        agent = self.agent()
        self.attach(agent, b'memo body', 'memo', 'txt')
        sources = ['notes.txt', 'docs', 'memo.txt', 'missing/memo.txt', 'example.test/page', 'how to cook pasta',
                   'camera']
        answer = await self.open(agent, ' ; '.join(sources))
        self.assertEqual(answer.outcome, 'result', answer.text)
        self.assertEqual(answer.meta['import'], 'file;directory;inline;inline;url;web_search;camera')
        source = answer.meta['source'].split(';')
        self.assertTrue(source[0].endswith('notes.txt') and source[1].endswith('docs'), source)
        self.assertEqual(source[2:], ['memo.txt', 'missing/memo.txt', 'https://example.test/page',
                                      'how to cook pasta', 'camera'])
        for expected in ('notes body', 'a.txt', 'memo body', 'page body', 'how to cook pasta result 1',
                         'https://found.example/1', 'camera is not available'):
            self.assertIn(expected, answer.text)
        self.assertEqual(answer.text.count('memo body'), 2, 'вложение по имени и вложение-фолбэк по последнему имени')
        self.assertEqual(len(self.codes(FAILED)), 1, 'провалилась только камера')
        self.assert_no_warnings(self.kernel, allowed=(FAILED,))
