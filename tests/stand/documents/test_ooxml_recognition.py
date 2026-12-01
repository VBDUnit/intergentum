# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пакет OOXML узнаётся по объявлению типов (ECMA-376 ч. 2): zip с частью `[Content_Types].xml`, формат — тип главной
части. Ни порядок записей zip, ни имена папок формат не решают (случай из жизни: docx, у которого первая запись —
папка `word/`, а объявление типов — в конце, открывался просмотрщиком архивов).

Пакеты собираются здесь же синтетически: настоящий документ из Word стоит рядом для сверки.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import hashlib
import importlib
import io
import zipfile

from kernel.rules import CheckContext
from tests.stand.documents._support import DOCX, MODULE, PPTX, DocumentsStandCase

WORD_MAIN = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'
SLIDES_MAIN = 'application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml'
MODEL_3MF = 'application/vnd.ms-package.3dmanufacturing-3dmodel+xml'


def content_types(main_part, main_type, padding=0):
    return (f'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/'
            f'content-types"><Default Extension="xml" ContentType="application/xml"/>'
            f'<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            f'<Override PartName="{main_part}" ContentType="{main_type}"/>' + ' ' * padding + '</Types>').encode()


def main_link(part):
    return ('<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="main" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
            f'officeDocument" Target="{part}"/></Relationships>').encode()


def package(entries):
    """`[(имя, байты)]` → zip в этом порядке записей (папка — имя на «/» и пустые байты)."""
    sink = io.BytesIO()
    with zipfile.ZipFile(sink, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return sink.getvalue()


BODY = b'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body/></w:document>'
#: Крупная несжимаемая часть до объявления типов — чтобы оно не попало в шапку чанка (цепочка хешей: deflate её не жмёт).
NOISE = b''.join(hashlib.sha256(str(index).encode()).digest() for index in range(2048))


class OoxmlRecognitionStand(DocumentsStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.formats = importlib.import_module(f'modules.{MODULE}.formats')     # копия, которую загрузил стенд

    def tree(self, spec):
        return self.kernel.rules.kernel_parse_assertion_tree_non_atomic(spec, format='structure', strict=True)

    async def check_async(self, spec, argument):
        return await self.tree(spec).check_async(argument, CheckContext(reason_depth=-1, language='en'))

    async def recognized(self, data):
        return await self.formats.recognize_chunk(self.chunk(data))

    async def test_word_document_is_decided_by_the_head(self):
        chunk = self.docx()
        self.assertIs(self.formats.recognize(self.formats.head_of(chunk)), self.formats.DOCX)
        self.assertIs(self.tree({'assert': 'document.is_content'}).check(chunk, CheckContext(reason_depth=-1)), True)

    async def test_declaration_last_and_a_folder_first_is_still_word(self):
        data = package([('word/', b''), ('word/media/noise.bin', NOISE), ('word/document.xml', BODY),
                        ('_rels/.rels', main_link('word/document.xml')),
                        ('[Content_Types].xml', content_types('/word/document.xml', WORD_MAIN))])
        chunk = self.chunk(data, None, 'docx')
        self.assertEqual(self.formats.recognize(self.formats.head_of(chunk)), self.formats.UNDECIDED)
        self.assertIs(await self.formats.recognize_chunk(chunk), self.formats.DOCX)
        self.assertIs(await self.check_async({'assert': 'document.is_content'}, chunk), True)
        self.assertIs(await self.check_async({'assert': 'document.is_docx'}, chunk), True)
        found = await self.effector('analyzer_document_is_content').invoke_async(chunk)
        self.assertEqual(found['value'], DOCX)
        detection = await self.kernel.multimodal.kernel_detect_content_type_or_ambiguity_async(chunk, 'docx')
        self.assertEqual(detection.content_type, DOCX)

    async def test_part_names_do_not_decide_the_format(self):
        """Главная часть Word не в `word/`, а в `ppt/` — формат всё равно Word: решает объявленный тип."""
        data = package([('[Content_Types].xml', content_types('/ppt/main.xml', WORD_MAIN)),
                        ('_rels/.rels', main_link('ppt/main.xml')), ('ppt/main.xml', BODY)])
        self.assertIs(await self.recognized(data), self.formats.DOCX)
        slides = package([('[Content_Types].xml', content_types('/content/deck.xml', SLIDES_MAIN)),
                          ('_rels/.rels', main_link('content/deck.xml')), ('content/deck.xml', b'<p:presentation/>')])
        self.assertIs(await self.recognized(slides), self.formats.PPTX)
        self.assertEqual((await self.effector('analyzer_document_is_content').invoke_async(self.chunk(slides)))['value'],
                         PPTX)

    async def test_plain_zip_and_other_packages_are_not_documents(self):
        plain = package([('word/document.xml', BODY), ('readme.txt', b'not a package')])
        model = package([('[Content_Types].xml', content_types('/3D/3dmodel.model', MODEL_3MF)),
                         ('3D/3dmodel.model', b'<model/>')])
        for data in (plain, model):
            with self.subTest(size=len(data)):
                self.assertIsNone(await self.recognized(data))
                self.assertIsNot(await self.check_async({'assert': 'document.is_content'}, self.chunk(data)), True)

    async def test_oversized_declaration_is_not_unpacked_past_the_limit(self):
        """Объявление типов больше предела (бомба на распознавании) — не документ; распаковка обрывается на пределе."""
        bomb = package([('[Content_Types].xml', content_types('/word/document.xml', WORD_MAIN,
                                                              padding=self.formats.CONTENT_TYPES_MAX + 1)),
                        ('word/document.xml', BODY)])
        self.assertLess(len(bomb), self.formats.CONTENT_TYPES_MAX // 100, 'сжатая часть мала, распакованная велика')
        self.assertIsNone(await self.recognized(bomb))
