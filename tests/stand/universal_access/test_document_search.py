# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стык поиска и адресного открытия на стенде с настоящей пересылкой и пулом."""
import importlib
import io
import zipfile
from pathlib import Path

from tests._support.frames import as_module
from tests.stand.universal_access._support import AccessStandCase


class DocumentSearch(AccessStandCase):
    async def test_exact_local_path_and_partial_text(self):
        self.write(b'needle ' + b'a' * 200, 'текст; итог.txt')
        outcome = await self.tool(self.agent(), 'open', path=self.path('текст; итог.txt'), source_sections='true',
                                  max_bytes_total='80')
        chunks = outcome.message.chunks_non_atomic()
        status = chunks[0].meta.find_visible('universal_access.result')[1]
        self.assertFalse(status['complete'], outcome.text)
        self.assertFalse(status['failed'], outcome.text)
        self.assertEqual(chunks[1].meta.find_visible('universal_access.content'),
                         (True, {'path': self.path('текст; итог.txt'), 'members': []}))
        self.assertIn('needle', chunks[1].text)

    async def test_directory_and_archive_search_by_content(self):
        self.write(b'ordinary needle in plain text', 'текст; итог.txt')
        self.write(b'%PDF-1.7\ntruncated', 'broken.pdf')
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('nested/use.txt', 'second needle')
            archive.writestr('unused.bin', b'needle appears only in an excluded member')
        self.write(data.getvalue(), 'inside.zip')
        answer = await self.tool(self.agent(), 'find_documents', query='needle', dir=self.workspace,
                                 extensions='txt,pdf')
        self.assertIn('текст; итог.txt —', answer.text)
        self.assertIn('inside.zip!/nested/use.txt', answer.text)
        self.assertIn('broken.pdf', answer.text)
        self.assertIn('incomplete', answer.text)
        self.assertNotIn('excluded member', answer.text)

    async def test_archive_budget_does_not_expand_unselected_members(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('small.txt', 'needle')
            archive.writestr('large.txt', 'other content ' * 1000)
            archive.writestr('excluded.bin', 'ignored data ' * 1000)
        self.write(data.getvalue(), 'data.zip')
        answer = await self.tool(self.agent(), 'open', path=self.path('data.zip'), source_sections='true',
                                 extensions='txt', max_unpacked_bytes='80')
        status = answer.message.chunks_non_atomic()[0].meta.find_visible('universal_access.result')[1]
        self.assertFalse(status['complete'])
        self.assertEqual(status['unpacked_bytes'], len('needle'))
        self.assertIn('needle', answer.text)
        self.assertIn('large.txt', answer.text)
        self.assertNotIn('excluded.bin', answer.text)

    async def test_7z_decoding_is_charged(self):
        fixture = Path(__file__).parents[1] / 'archives' / 'fixtures' / 'sample_ppmd.7z'
        self.write(fixture.read_bytes(), 'data.7z')
        agent = self.agent()
        args = dict(path=self.path('data.7z'), source_sections='true', extensions='txt')
        complete = await self.tool(agent, 'open', **args)
        status = complete.message.chunks_non_atomic()[0].meta.find_visible('universal_access.result')[1]
        self.assertTrue(status['complete'], complete.text)
        self.assertGreaterEqual(status['unpacked_bytes'], 48)
        limited = await self.tool(agent, 'open', max_unpacked_bytes='40', **args)
        status = limited.message.chunks_non_atomic()[0].meta.find_visible('universal_access.result')[1]
        self.assertFalse(status['complete'], limited.text)
        self.assertLessEqual(status['unpacked_bytes'], 40)

    async def test_pdf_keeps_original_page_numbers(self):
        engine = importlib.import_module('modules.documents.engine')
        pdf = engine.merge_pdf([(self.pdf(text), None) for text in ('First page', ' ', 'needle on third page')])
        self.write(pdf, 'report.pdf')
        answer = await self.tool(self.agent(), 'open', path=self.path('report.pdf'), source_sections='true')
        chunks = [chunk for chunk in answer.message.chunks_non_atomic()
                  if chunk.meta.find_visible('documents.source_unit')[0]]
        self.assertEqual([chunk.meta.find_visible('documents.source_unit')[1]['number'] for chunk in chunks],
                         [1, 2, 3], answer.text)
        self.assertFalse(chunks[1].text)
        self.assertIn('needle', chunks[2].text)
        found = await self.tool(self.agent(), 'find_documents', query='needle', dir=self.workspace)
        self.assertIn('report.pdf — Page 3', found.text)

    async def test_xlsx_after_hidden_sheet(self):
        engine = importlib.import_module('modules.documents.engine')
        sheets = ''.join(f'<sheet name="{name}"><table><tr><td>{value}</td></tr></table></sheet>'
                         for name, value in (('Start', 'first'), ('Hidden', 'hidden text'), ('Продажи', 'needle')))
        original = engine.create('<workbook>' + sheets + '</workbook>', to='xlsx', markup='html')
        output = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(original)) as source, zipfile.ZipFile(output, 'w') as dest:
            for member in source.namelist():
                body = source.read(member)
                if member == 'xl/workbook.xml':
                    body = body.replace(b'name="Hidden"', b'name="Hidden" state="hidden"')
                dest.writestr(member, body)
        self.write(output.getvalue(), 'sales.xlsx')
        found = await self.tool(self.agent(), 'find_documents', query='needle', dir=self.workspace)
        self.assertIn('sales.xlsx — Sheet 3 — Продажи', found.text)

    async def test_docx_uses_viewer_page_for_one_long_paragraph(self):
        engine = importlib.import_module('modules.documents.engine')
        docx = engine.create('ordinary paragraph words ' * 500 + 'uniquefinaltoken', to='docx')
        agent = self.agent()
        hint = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
        chunk = self.attach(agent, docx, 'layout', 'docx', hint)
        with as_module('tester'):
            info = self.kernel.multimodal.kernel_get_effector_atomic('analyzer_document_info')
            pages = (await info.invoke_async(chunk))['pages']
        self.assertGreater(pages, 1)
        self.write(docx, 'layout.docx')
        found = await self.tool(agent, 'find_documents', query='uniquefinaltoken', dir=self.workspace)
        self.assertIn(f'layout.docx — Page {pages}', found.text)

    async def test_failure_only_is_not_a_complete_negative(self):
        self.write(b'%PDF-1.7\ntruncated', 'broken.pdf')
        agent = self.agent()
        opened = await self.tool(agent, 'open', path=self.path('broken.pdf'), source_sections='true')
        header, refusal = opened.message.chunks_non_atomic()
        self.assertFalse(header.meta.find_visible('universal_access.result')[1]['complete'])
        self.assertFalse(refusal.text)
        self.assertTrue(refusal.meta.find_visible('documents.refusal')[0])
        found = await self.tool(agent, 'find_documents', query='needle', dir=self.workspace)
        self.assertIn('No matches in the part that was searched', found.text)
        self.assertIn('broken.pdf', found.text)
