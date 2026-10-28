# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Утверждения и эффекторы распознавания модуля документов на стенде (арх §9, §11): по байтам при лживой подсказке;
pdf и «документ ли» — синхронно по шапке; docx, pptx, xlsx — синхронно, если шапка назвала части пакета, иначе по
оглавлению zip; шифрование, страницы, таблицы и комбинатор — асинхронно анализатором модуля в пуле; токены — плашка.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.rules import CheckContext
from tests.stand.documents._support import DOCX, PDF, PPTX, DocumentsStandCase


class AssertionsStand(DocumentsStandCase):
    def tree(self, spec):
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)

    def check(self, spec, argument):
        return self.tree(spec).check(argument, CheckContext(reason_depth=-1, language='en'))

    async def check_async(self, spec, argument):
        return await self.tree(spec).check_async(argument, CheckContext(reason_depth=-1, language='en'))

    async def test_recognition_by_bytes_not_by_hint(self):
        lying = self.chunk(self.engine.create('# x', to='pdf'), DOCX, 'docx')
        self.assertIs(self.check({'assert': 'document.is_pdf'}, lying), True)
        self.assertIs(self.check({'assert': 'document.is_content'}, lying), True)
        self.assertIsNot(await self.check_async({'assert': 'document.is_docx'}, lying), True)
        text = self.chunk(b'hello world', PDF, 'pdf')
        self.assertIsNot(self.check({'assert': 'document.is_content'}, text), True)
        self.assertIn('not PDF', str(self.check({'assert': 'document.is_pdf'}, text)))

    async def test_office_format_by_package_parts(self):
        deck = self.pptx()
        self.assertIs(await self.check_async({'assert': 'document.is_pptx'}, deck), True)
        self.assertIsNot(await self.check_async({'assert': 'document.is_xlsx'}, deck), True)
        found = await self.effector('analyzer_document_is_content').invoke_async(self.docx())
        self.assertEqual(found['value'], DOCX)

    async def test_properties_in_the_pool(self):
        deck = self.pptx(('a', 'b', 'c'))
        self.assertIs(await self.check_async({'assert': 'document.page_count_in_range', 'min': 3, 'max': 3}, deck),
                      True)
        self.assertIsNot(await self.check_async({'assert': 'document.page_count_in_range', 'max': 2}, deck), True)
        self.assertIs(await self.check_async({'assert': 'document.has_tables'}, self.docx()), True)
        self.assertIsNot(await self.check_async({'assert': 'document.is_encrypted'}, self.docx()), True)
        spec = {'assert': 'document.measure', 'measure': 'format', 'inner': {'assert': 'str.value_in',
                                                                            'values': ['pptx']}}
        self.assertIs(await self.check_async(spec, deck), True)

    async def test_tokens_are_the_stub(self):
        for chunk, hint in ((self.pdf(), PDF), (self.pptx(), PPTX)):
            name = f'get_{self.kernel.multimodal.kernel_normalize_type_hint_atomic(hint)}_tokens'
            ok, found = self.effector(name).try_invoke(chunk)
            self.assertTrue(ok)
            self.assertEqual(found['value'], 40)

    async def test_prose_on_two_languages(self):
        tree = self.tree({'assert': 'document.page_count_in_range', 'min': 1, 'max': 5})
        self.assertIn('1', tree.prose('ru'))
        self.assertIn('pages', tree.prose('en'))
