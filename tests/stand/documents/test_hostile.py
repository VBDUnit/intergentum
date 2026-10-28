# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Враждебный и битый вход (навык content-modules §10, догма 7 — безопасность умолчанием): битый пакет и zip-бомба
(document.xml в сотни мегабайт нулей) — честный отказ текстом, без зависания и без падения процесса системы; разбор
идёт в воркере пула, защита — вегетативка библиотек, механизм в тексте агенту не называется.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import io
import zipfile

from tests.stand.documents._support import DOCX, DocumentsStandCase

CONTENT_TYPES = (b'<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                 b'<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-'
                 b'officedocument.wordprocessingml.document.main+xml"/></Types>')
BOMB_MIB = 640


def package(document):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED, compresslevel=9) as sink:
        sink.writestr('[Content_Types].xml', CONTENT_TYPES)
        with sink.open('word/document.xml', 'w', force_zip64=True) as part:
            document(part)
    return out.getvalue()


class HostileStand(DocumentsStandCase):
    async def test_broken_package_is_a_text_refusal(self):
        broken = self.chunk(package(lambda part: part.write(b'<w:document><w:body><w:p>')), DOCX, 'docx')
        answer = await self.text('read_document', file_path=(broken,))
        self.assertTrue(answer, answer)
        self.assertNotIn('Traceback', answer)

    async def test_zip_bomb_is_refused_without_naming_the_guard(self):
        def zeros(part):
            block = b'\0' * (1 << 20)
            for _ in range(BOMB_MIB):
                part.write(block)
        bomb = self.chunk(package(zeros), DOCX, 'docx')
        answer = await self.text('read_document', file_path=(bomb,))
        self.assertIn('too heavy', answer)
        for word in ('serotonin', 'cortisol', 'Limit', 'vegetat'):
            self.assertNotIn(word, answer)
