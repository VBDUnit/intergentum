# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Reopen the actual files delivered by the document facades."""
from io import BytesIO
from zipfile import ZipFile
from xml.etree import ElementTree as ET

from tests.stand.documents.test_doors import _DocumentsFacadeCase
from tests.stand.typhon_heavy._snapshots import SnapshotChecks


class OfficeSnapshots(SnapshotChecks, _DocumentsFacadeCase):
    async def test_edit_after_export_and_keep_the_old_versions(self):
        chunks = await self.snapshots('Documents', '''
import docx, openpyxl, pptx
d = docx.Document()
d.add_paragraph("draft")
b = openpyxl.Workbook()
b.active["B7"] = 6
from openpyxl.worksheet.datavalidation import DataValidation
other = b.create_sheet("Other")
other["A1"] = "=1+2"
v = DataValidation(type="list", formula1='"y,n"')
other.add_data_validation(v)
v.add("B2:B5")
p = pptx.Presentation()
p.slides.add_slide(p.slide_layouts[0])
print(d, b, p, sep="", end="")
publish_result(d, b, p, sep="", end="")
d.add_paragraph("final")
b.active["B7"] = 125
p.slides.add_slide(p.slide_layouts[0])
publish_result(d, b, p, sep="", end="")
exit([d, b, p])''', returning=True)
        self.assertEqual([x.extension for x in chunks], ['docx', 'xlsx', 'pptx'] * 2)
        self.assertEqual(len(self.preview), 3)
        self.assertFalse(self.result.files_touched['written'])
        for index, data in enumerate((self.preview, chunks[:3], chunks[3:], self.result.value)):
            doc, book, slides = [ZipFile(BytesIO(x[0] if index == 3 else self.payload(x))) for x in data]
            with doc, book, slides:
                self.assertEqual(b'final' in doc.read('word/document.xml'), index >= 2)
                sheet = ET.fromstring(book.read('xl/worksheets/sheet1.xml'))
                self.assertEqual(sheet.find('.//{*}c[@r="B7"]/{*}v').text, '125' if index >= 2 else '6')
                self.assertIn(b'1+2', book.read('xl/worksheets/sheet2.xml'))
                self.assertIn(b'B2:B5', book.read('xl/worksheets/sheet2.xml'))
                self.assertEqual('ppt/slides/slide2.xml' in slides.namelist(), index >= 2)

    async def test_office_type_is_taken_from_the_package(self):
        chunks = await self.snapshots('Documents', '''
import docx
publish_result(docx.Document(), end="")
"done"''')
        docx = self.payload(chunks[0])
        main = b'application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml'
        macro = b'application/vnd.ms-word.document.macroEnabled.main+xml'
        for name, kind in [('macro.docx', macro), ('inconsistent.docx', main)]:
            data = BytesIO()
            with ZipFile(BytesIO(docx)) as src, ZipFile(data, 'w') as dst:
                self.assertIn(main, src.read('[Content_Types].xml'))
                for part in src.namelist():
                    raw = src.read(part)
                    if part == '[Content_Types].xml':
                        raw = raw.replace(main, kind)
                    dst.writestr(part, raw)
                dst.writestr('word/vbaProject.bin', b'inert test marker')
            self.put(name, data.getvalue())
        chunks = await self.snapshots('Documents', f'''
import docx
a = docx.Document({self.work + "/macro.docx"!r})
b = docx.Document({self.work + "/inconsistent.docx"!r})
publish_result(a, b, a, sep="", end="")
a''', returning=True)
        self.assertIn('VBA project', chunks[1].text)
        self.assertEqual(self.result.value[1:], ('application/vnd.ms-word.document.macroEnabled.12', 'docm'))
        for chunk in (chunks[0], chunks[2]):
            self.assertEqual((chunk.type_hint, chunk.extension), self.result.value[1:])
            with ZipFile(BytesIO(self.payload(chunk))) as z:
                self.assertEqual(z.read('word/vbaProject.bin'), b'inert test marker')
                self.assertIn(macro, z.read('[Content_Types].xml'))

    async def test_sheet_preparation_is_shared_and_recoverable(self):
        chunks = await self.snapshots('Documents', '''
from openpyxl import Workbook
from openpyxl.worksheet.datavalidation import DataValidation
b = Workbook()
v = DataValidation(type="list", formula1='"y,n"')
b.active.add_data_validation(v)
publish_result(b"before", b, b"after", sep="", end="")
v.add("A2:A8")
publish_result(b, end="")
"done"''')
        self.assertIn('validation has no cells', chunks[1].text)
        self.assertEqual([self.payload(chunks[k]) for k in (0, 2)], [b'before', b'after'])
        with ZipFile(BytesIO(self.payload(chunks[3]))) as book:
            self.assertIn(b'A2:A8', book.read('xl/worksheets/sheet1.xml'))

    async def test_pdf_checks_apply_to_both_writers(self):
        path = self.work + '/input.pdf'
        chunks = await self.snapshots('Documents', f'''
from pypdf import PdfWriter
from PyPDF2 import PdfMerger
w = PdfWriter()
publish_result(w, end="")
w.add_blank_page(80, 90)
w.write({path!r})
m = PdfMerger()
m.append({path!r})
print(w, m, sep="", end="")
publish_result(w, m, sep="", end="")
try:
    w.encrypt("test")
except ValueError:
    pass
publish_result(w, b"next", sep="", end="")
m''', returning=True)
        self.assertIn('without pages', chunks[0].text)
        self.assertIn('encryption', chunks[3].text)
        self.assertEqual(self.payload(chunks[4]), b'next')
        self.assertEqual(self.result.value[1:], ('application/pdf', 'pdf'))
        for data in [self.result.value[0]] + [self.payload(x) for x in self.preview + chunks[1:3]]:
            self.assertTrue(data.startswith(b'%PDF-'))
            self.assertIn(b'%%EOF', data)

        await self.routes('Documents', f'from PyPDF2 import PdfMerger\nobj = PdfMerger()\nobj.append({path!r})', 'pdf')

    async def test_pdf_image_lifetime(self):
        from tests.stand.documents.test_tools import _pdf_objects
        self.put('image.pdf', _pdf_objects([
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 /MediaBox [0 0 100 100] >>",
            b"<< /Type /Page /Parent 2 0 R /Contents 5 0 R /Resources << /XObject << /Red 4 0 R >> >> >>",
            b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /BitsPerComponent 8 "
            b"/ColorSpace /DeviceRGB /Length 3 >>\nstream\nabc\nendstream",
            b"<< /Length 7 >>\nstream\n/Red Do\nendstream"]))
        chunks = await self.snapshots('Documents', f'''
from pypdf import PdfReader
r = PdfReader({self.work + "/image.pdf"!r})
image = r.pages[0].images[0]
publish_result(image, image.data, sep="", end="")
r.close()
publish_result(image, end="")
"done"''')
        self.assertEqual(chunks[0].type_hint, 'image/png')
        self.assertEqual(self.payload(chunks[0]), self.payload(chunks[1]))
        self.assertIn('closed', chunks[2].text)

        await self.routes('Documents', f'''from pypdf import PdfReader
reader = PdfReader({self.work + "/image.pdf"!r})
obj = reader.pages[0].images[0]''', 'png')


class DrawingSnapshots(SnapshotChecks, _DocumentsFacadeCase):
    async def test_codes_and_writer_formats(self):
        chunks = await self.snapshots('Codes', '''
import qrcode, barcode
from qrcode.image.svg import SvgPathImage
from barcode.writer import ImageWriter
qr = qrcode.make("roundtrip", box_size=5)
im = qr.get_image()
svg = qrcode.make("vector", image_factory=SvgPathImage)
barcode1 = barcode.get("ean13", "123456789012")
barcode2 = barcode.get("ean13", "123456789012", writer=ImageWriter())
print(qr, im, svg, barcode1, barcode2, sep="", end="")
publish_result(qr, im, svg, barcode1, barcode2, sep="", end="")
assert pyzbar.pyzbar.decode(im.to_png())[0].data == b"roundtrip"
exit([qr, im, svg, barcode1, barcode2])''', returning=True)
        self.assertEqual([x.extension for x in chunks], ['png', 'png', 'svg', 'svg', 'png'])
        for i, chunk in enumerate(chunks):
            data = self.payload(chunk)
            self.assertEqual(data, self.payload(self.preview[i]))
            self.matches(chunk, self.result.value[i])
            if chunk.extension == 'svg':
                self.assertTrue(ET.fromstring(data).tag.endswith('svg'))
            else:
                self.assertEqual(data[:8], b'\x89PNG\r\n\x1a\n')
        self.assertFalse(self.result.files_touched['written'])

    async def test_figure_selected_by_object_and_uses_savefig_dpi(self):
        import struct
        path = self.work + '/explicit.png'
        chunks = await self.snapshots('Matplotlib', f'''
a = plt.figure(figsize=(3, 2), dpi=80)
plt.plot([1, 2, 3], [3, 1, 2])
plt.rcParams["savefig.dpi"] = 100
b = plt.figure(figsize=(1, 1))
a.savefig({path!r})
print(a, end="")
publish_result(a, plt.gcf(), sep="", end="")
a''', returning=True)
        self.matches(chunks[0], self.result.value)
        self.assertEqual(self.payload(chunks[0]), self.read('explicit.png'))
        self.assertEqual(self.payload(chunks[0]), self.payload(self.preview[0]))
        self.assertEqual([struct.unpack('>II', self.payload(c)[16:24]) for c in chunks],
                         [(300, 200), (100, 100)])

    async def test_document_and_drawing_channels(self):
        for setup, ext in [('import docx\nobj = docx.Document()\nobj.add_paragraph("version")', 'docx'),
                           ('import openpyxl\nobj = openpyxl.Workbook()\nobj.active["B7"] = 125', 'xlsx'),
                           ('import pptx\nobj = pptx.Presentation()\nobj.slides.add_slide(obj.slide_layouts[0])', 'pptx'),
                           ('import pypdf\nobj = pypdf.PdfWriter()\nobj.add_blank_page(80, 90)', 'pdf')]:
            await self.routes('Documents', setup, ext)
        await self.routes('Matplotlib', 'obj = plt.figure(figsize=(2, 1))\nplt.plot([1, 2], [2, 1])', 'png')
        await self.routes('Codes', 'import qrcode\nobj = qrcode.make("roundtrip")', 'png')
        await self.routes('Codes', 'import qrcode\nobj = qrcode.make("roundtrip").get_image()', 'png')
        for fmt, ext in [('JPEG', 'jpg'), ('GIF', 'gif')]:
            await self.routes('Codes', f'''import barcode
from barcode.writer import ImageWriter
obj = barcode.get("ean13", "123456789012", writer=ImageWriter(format="{fmt}"))''', ext)
