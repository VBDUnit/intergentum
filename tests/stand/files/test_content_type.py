# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд: тип контента файла — ручкой менеджера мультимодальности (арх §7 `read_binary_file`, §8
`detect_binary_content_type_pf`, §11 `binary.content_type_is`; 043 §7а). Анализаторы распознавания регистрирует
«контент-модуль» стенда кадром контекста: формат PNG, семейство картинок, спор zip/docx.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
from kernel.entities.chunks import BinaryChunk
from kernel.multimodal import EXECUTION_IN_PROCESS_ONLY, UNIVERSAL_BINARY, Analyzer, SingleShotSession
from kernel.rules import CheckContext
from tests._support.frames import as_module
from tests.stand.files import test_tools_binary
from tests.stand.files.test_tools_reading import ToolsCase

PNG = b'\x89PNG\r\n\x1a\n' + bytes(64)
ZIP = b'PK\x03\x04' + bytes(64)
DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'


class PngFormat(SingleShotSession):
    def process(self, input, parameters):
        head = input.try_read(0, 8)
        return {'value': 'image/png', 'extensions': ['png']} if bytes(head or b'') == PNG[:8] else False


class ImageFamily(SingleShotSession):
    def process(self, input, parameters):
        head = input.try_read(0, 8)
        return {'value': 'image'} if bytes(head or b'') == PNG[:8] else None


class ZipFormat(SingleShotSession):
    def process(self, input, parameters):
        head = input.try_read(0, 4)
        return {'value': 'application/zip', 'extensions': ['zip']} if bytes(head or b'') == ZIP[:4] else {'value': None}


class DocxFormat(SingleShotSession):
    def process(self, input, parameters):
        head = input.try_read(0, 4)
        return {'value': DOCX, 'extensions': ['docx']} if bytes(head or b'') == ZIP[:4] else {'value': False}


class ContentTypeStand(ToolsCase):
    call_feed = test_tools_binary.BinaryTest.call_feed

    async def asyncSetUp(self):
        await super().asyncSetUp()
        for name, session in (('analyzer_image_png_is_content', PngFormat), ('analyzer_image_is_content', ImageFamily),
                              ('analyzer_archive_zip_is_content', ZipFormat),
                              ('analyzer_document_docx_is_content', DocxFormat)):
            with as_module('content'):
                self.kernel.multimodal.kernel_register_effector_atomic(Analyzer(
                    name=name, session=session, universality=UNIVERSAL_BINARY, execution=EXECUTION_IN_PROCESS_ONLY,
                    max_duration=9.05))

    async def read_hint(self, name):
        message = await self.call_feed('read_binary_file', path=self.rel(name))
        chunks = [chunk for chunk in message.chunks if isinstance(chunk, BinaryChunk)]
        self.assertEqual(len(chunks), 1)
        return chunks[0].type_hint

    async def test_read_binary_file_sets_the_hint(self):
        self.put('logo.dat', PNG)
        self.assertEqual(await self.read_hint('logo.dat'), 'image/png', 'формат бьёт семейство, расширение не нужно')
        self.put('report.docx', ZIP)
        self.assertEqual(await self.read_hint('report.docx'), DOCX, 'спор форматов решает расширение')
        self.put('bundle.bin', ZIP)
        self.assertIsNone(await self.read_hint('bundle.bin'), 'неоднозначно — без подсказки')
        self.put('notes.txt', b'plain text')
        self.assertIsNone(await self.read_hint('notes.txt'), 'не распознан — без подсказки')

    async def test_detect_public_function_both_forms(self):
        self.put('a.zip', ZIP)
        self.put('b.bin', ZIP)
        modules = self.kernel.modules
        with as_module('tester'):
            hint, candidates, ambiguous = modules.kernel_call_module_function_non_atomic(
                'files', 'detect_binary_content_type_pf', self.rel('a.zip'))
            self.assertEqual((hint, ambiguous), ('application/zip', False))
            self.assertEqual({c[0] for c in candidates}, {'application/zip', DOCX})
            hint, candidates, ambiguous = await modules.kernel_call_module_function_async(
                'files', 'detect_binary_content_type_pf_async', self.rel('b.bin'))
            self.assertEqual((hint, ambiguous, len(candidates)), (None, True, 2))

    async def test_assertion_content_type_is(self):
        self.put('pic.dat', PNG)
        self.put('box.bin', ZIP)
        rules = self.kernel.rules

        async def check(type_, name):
            tree = rules.kernel_parse_assertion_tree_non_atomic({'assert': 'binary.content_type_is', 'type': type_},
                                                                format='structure', strict=True)
            return await tree.check_async(self.rel(name), CheckContext(reason_depth=-1, language='en'))

        self.assertIs(await check('image/png', 'pic.dat'), True)
        self.assertIs(await check('IMAGE', 'pic.dat'), True, 'семейство включает свой формат')
        self.assertIn('not image/jpeg', str(await check('image/jpeg', 'pic.dat')))
        self.assertIn('ambiguous', str(await check('application/zip', 'box.bin')))
