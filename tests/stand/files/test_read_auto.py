# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общий read_file: выбор доставки, границы исходных байтов, исходное вложение и строгая текстовая дверь GUI."""
from kernel.entities.chunks import BinaryChunk
from kernel.multimodal import EXECUTION_IN_PROCESS_ONLY, UNIVERSAL_BINARY, Analyzer, SingleShotSession
from tests._support.frames import as_module
from tests.stand.files import test_tools_binary as binary_tools
from tests.stand.files.test_tools_reading import ToolsCase


class PdfHeader(SingleShotSession):
    def process(self, input, parameters):
        head = input.try_read(0, 5)
        return {'value': 'application/pdf', 'extensions': ['pdf']} if bytes(head or b'') == b'%PDF-' else None


class AutoReadTest(ToolsCase):
    call_feed = binary_tools.BinaryTest.call_feed

    async def yaml(self, name, **arguments):
        text = await self.call(name, format='yaml', **arguments)
        return self.kernel.kernel_load_yaml_non_atomic(text)

    async def result(self, path, **arguments):
        return (await self.call_feed('read_file', path=path, **arguments)).chunks

    async def assert_attachment(self, path, data, **arguments):
        chunks = await self.result(path, **arguments)
        self.assertEqual(len(chunks), 1)
        self.assertIsInstance(chunks[0], BinaryChunk)
        self.assertEqual(bytes(await chunks[0].read_async(0, chunks[0].size)), data)
        return chunks[0]

    async def test_small_text_uses_existing_numbers_and_yaml_metadata(self):
        self.put('notes.txt', 'one\r\ntwo\r\n')
        self.assertIn('1→one', await self.call('read_file', path=self.rel('notes.txt')))
        data = await self.yaml('read_file', path=self.rel('notes.txt'))
        self.assertEqual(data['text'], 'one\r\ntwo\r\n')
        self.assertEqual(data['newline'], 'crlf')

    async def test_threshold_counts_source_bytes_and_is_inclusive(self):
        self.module_state.SETTINGS.tools.read_auto_text_max_size = 8
        self.put('border.txt', 'яяяя')       # 8 байт UTF-8
        self.assertIn('яяяя', await self.call('read_file', path=self.rel('border.txt')))
        self.put('large.txt', 'яяяяя')
        chunk = await self.assert_attachment(self.rel('large.txt'), 'яяяяя'.encode(), max_len='1')
        self.assertEqual(chunk.visible_name, 'large.txt')

    async def test_binary_is_returned_intact_even_with_max_len(self):
        raw = bytes(range(256)) * 2
        self.put('picture.bin', raw)
        await self.assert_attachment(self.rel('picture.bin'), raw, max_len='1')

    async def test_attachment_forces_original_small_text_bytes(self):
        raw = b'\xef\xbb\xbfone\r\ntwo\r\n'
        self.put('original.txt', raw)
        await self.assert_attachment(self.rel('original.txt'), raw, mode='attachment', max_len='1', format='yaml')

    async def test_text_mode_ignores_auto_size_and_keeps_not_text_refusal(self):
        self.module_state.SETTINGS.tools.read_auto_text_max_size = 2
        self.put('large.txt', 'long text')
        data = await self.yaml('read_file', path=self.rel('large.txt'), mode='text', max_len='4')
        self.assertEqual(data['text'], 'long')
        self.assertTrue(data['truncated'])
        self.put('binary.bin', b'\x00\xff\x01')
        refused = await self.yaml('read_file', path=self.rel('binary.bin'), mode='text')
        self.assertTrue(refused['not_text'])

    async def test_bom_encodings_and_empty_file_are_text(self):
        for name, raw, expected in (('utf16.txt', 'текст'.encode('utf-16'), 'текст'),
                                    ('utf8.txt', 'текст'.encode('utf-8-sig'), 'текст'),
                                    ('empty.txt', b'', None)):
            self.put(name, raw)
            chunks = await self.result(self.rel(name))
            self.assertTrue(all(not isinstance(c, BinaryChunk) for c in chunks))
            if expected:
                self.assertIn(expected, ''.join(c.text for c in chunks))

    async def test_bad_mode_and_missing_file_are_explicit_refusals(self):
        self.put('a.txt', 'x')
        self.assertIn('mode', await self.call('read_file', path=self.rel('a.txt'), mode='guess'))
        self.assertIn('missing', await self.call('read_file', path=self.rel('missing')))

    async def test_auto_preserves_bytes_when_the_selected_encoding_is_damaged(self):
        self.put('broken.txt', b'hello\xffworld')
        await self.assert_attachment(self.rel('broken.txt'), b'hello\xffworld', encoding='utf-8')
        text = await self.call('read_file', path=self.rel('broken.txt'), mode='text', encoding='utf-8')
        self.assertIn('\ufffd', text)

    async def test_file_result_has_no_automatic_result_compression(self):
        tool, _alias = self.kernel.tools.kernel_find_tool_atomic('read_file')
        self.assertNotIn('compress.result_prompt', dict(tool.meta))

    async def test_recognized_binary_with_an_ascii_header_is_an_attachment(self):
        with as_module('content'):
            self.kernel.multimodal.kernel_register_effector_atomic(Analyzer(
                name='analyzer_document_pdf_is_content', session=PdfHeader, universality=UNIVERSAL_BINARY,
                execution=EXECUTION_IN_PROCESS_ONLY, max_duration=9.05))
        raw = b'%PDF-1.4\nASCII data without control characters\n%%EOF'
        self.put('document.pdf', raw)
        chunk = await self.assert_attachment(self.rel('document.pdf'), raw)
        self.assertEqual(chunk.type_hint, 'application/pdf')

    async def test_virtual_volume_and_virtual_twin_follow_the_same_choice(self):
        await self.call('create_virtual_disk', name='/auto-read', size='4MB', children_visible='false')
        await self.call('write_file', path='/auto-read/a.txt', text='hello')
        self.assertIn('hello', await self.call('virt_read_file', path='/auto-read/a.txt'))
        await self.assert_attachment('/auto-read/a.txt', b'hello', mode='attachment')
