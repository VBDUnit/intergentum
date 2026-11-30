# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Изображения при создании документа и просмотре готового пакета."""
import importlib
import io
import posixpath
import struct
import xml.etree.ElementTree as ET
import zipfile
import zlib
from base64 import b64decode
from unittest.mock import patch

from kernel.entities.chunks import BinaryChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from tests.stand.documents._support import DocumentsStandCase, rewrite_ooxml


NAME = 'Схема цеха.svg'
SVG = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 20">'
       b'<defs><linearGradient id="g"><stop stop-color="#d00"/>'
       b'<stop offset="1" stop-color="#00d"/></linearGradient></defs>'
       b'<path d="M2 2 H38 V18 H2 Z" stroke="#0b4" stroke-width="1" fill="url(#g)" opacity=".6"/></svg>')
LAYOUT = {
    'docx': '<p>{}</p>',
    'pptx': '<presentation><slide layout="blank">{}</slide></presentation>',
    'xlsx': '<workbook><sheet name="Plan">{}</sheet></workbook>',
}
W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
REL = 'http://schemas.openxmlformats.org/package/2006/relationships'


def markup(fmt, name=NAME, vector=False):
    svg = ' svg="vector"' if vector else ''
    position = 'position:absolute;left:12pt;top:12pt;' if fmt == 'pptx' else ''
    placement = f'style="{position}width:72pt;height:36pt"'
    return LAYOUT[fmt].format(f'<img src="{name}" {placement}{svg}/>')


def header_picture(docx, png, vector_target):
    """Перенести рисунок в отдельную часть с собственными отношениями."""
    with zipfile.ZipFile(io.BytesIO(docx)) as package:
        parts = {name: package.read(name) for name in package.namelist()}
    root = ET.fromstring(parts['word/document.xml'])
    body = root.find(f'{{{W}}}body')
    paragraph = body.find(f'{{{W}}}p')
    body.remove(paragraph)
    section = body.find(f'{{{W}}}sectPr')
    section.insert(0, ET.Element(f'{{{W}}}headerReference',
                                 {f'{{{W}}}type': 'default', f'{{{R}}}id': 'rIdLogo'}))
    header = ET.Element(f'{{{W}}}hdr')
    header.append(paragraph)
    parts['word/document.xml'] = ET.tostring(root)
    parts['word/bands/logo.xml'] = ET.tostring(header)
    parts['word/_rels/document.xml.rels'] = parts['word/_rels/document.xml.rels'].replace(
        b'</Relationships>',
        f'<Relationship Id="rIdLogo" Type="{R}/header" Target="bands/logo.xml"/></Relationships>'.encode())
    parts['[Content_Types].xml'] = parts['[Content_Types].xml'].replace(
        b'</Types>',
        b'<Override PartName="/word/bands/logo.xml" ContentType="application/'
        b'vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
        b'<Override PartName="/word/media/header.asset" ContentType="image/svg+xml"/></Types>')

    body_rels = ET.fromstring(parts['word/_rels/document.xml.rels'])
    media = {item.get('Target').rsplit('.', 1)[-1]: item.get('Id')
             for item in body_rels if item.get('Type') == R + '/image'}
    parts['word/bands/_rels/logo.xml.rels'] = (
        f'<Relationships xmlns="{REL}">'
        f'<Relationship Target="../media/header.png" Id="{media["png"]}" Type="{R}/image"/>'
        f'<Relationship Target="../media/{vector_target}" Id="{media["svg"]}" Type="{R}/image"/>'
        f'</Relationships>').encode()
    parts['word/media/header.png'] = png
    parts['word/media/header.asset'] = SVG
    result = io.BytesIO()
    with zipfile.ZipFile(result, 'w', zipfile.ZIP_DEFLATED) as package:
        for name, content in parts.items():
            package.writestr(name, content)
    return result.getvalue()


class MediaStand(DocumentsStandCase):
    def attachment(self, data, name, hint):
        stem, extension = name.rsplit('.', 1)
        identifier = new_identifier_with_custom_tail(ChunkId, stem)
        return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            data, type_hint=hint, extension=extension, identifier=identifier)

    def _png(self, data):
        microimg = importlib.import_module('modules.documents.lib.microimg')
        return microimg.decode(data, want_format='bgra8').frames[0]

    async def test_slide_relationships_resolve_each_picture_chart_and_workbook(self):
        pixel = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAIAAAUAAQyuF2kAAAAASUVORK5CYII=')
        picture = self.attachment(pixel, 'pixel.png', 'image/png')
        image = '<img src="pixel.png" style="position:absolute;left:1pt;top:1pt;width:6pt;height:6pt"/>'
        slides = []
        for value, copies in ((17, 100), (39, 1)):
            chart = (f'<chart type="bar" title="Chart {value}"><series name="Total"><point cat="A" val="{value}"/>'
                     '</series></chart>')
            slides.append('<slide>' + chart + image * copies + '<notes>Note</notes></slide>')
        made, = await self.answer('create_document', content='<presentation>' + ''.join(slides)
                                  + '</presentation>', format='pptx', objects=(picture,))

        def relationships(package, owner):
            folder, name = posixpath.split(owner)
            xml = package.read(posixpath.join(folder, '_rels', name + '.rels'))
            entries = ET.fromstring(xml)
            result = {e.attrib['Id']: (e.attrib['Type'], posixpath.normpath(
                posixpath.join(folder, e.attrib['Target']))) for e in entries}
            self.assertEqual(len(result), len(entries), owner)
            return result

        data = await self.body(made)
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            for number, (value, copies) in enumerate(((17, 100), (39, 1)), 1):
                owner = f'ppt/slides/slide{number}.xml'
                slide = ET.fromstring(package.read(owner))
                links = relationships(package, owner)
                pictures = slide.findall('.//{*}blip')
                self.assertEqual(len(pictures), copies)
                for blip in pictures:
                    role, target = links[blip.attrib[f'{{{R}}}embed']]
                    self.assertEqual(role, R + '/image')
                    self.assertEqual(package.read(target), pixel)
                role, target = links[slide.find('.//{*}chart').attrib[f'{{{R}}}id']]
                self.assertEqual(role, R + '/chart')
                chart = ET.fromstring(package.read(target))
                ref = chart.find('{*}externalData').attrib[f'{{{R}}}id']
                role, workbook = relationships(package, target)[ref]
                self.assertEqual(role, R + '/package')
                types = ET.fromstring(package.read('[Content_Types].xml'))
                by_part = {t.attrib['PartName']: t.attrib['ContentType'] for t in types.findall('{*}Override')}
                by_ext = {t.attrib['Extension']: t.attrib['ContentType'] for t in types.findall('{*}Default')}
                self.assertEqual(by_part.get('/' + workbook, by_ext.get('xlsx')),
                                 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
                with zipfile.ZipFile(io.BytesIO(package.read(workbook))) as book:
                    sheet = ET.fromstring(book.read('xl/worksheets/sheet1.xml'))
                    self.assertEqual(int(sheet.findtext('.//{*}c[@r="B2"]/{*}v')), value)

        # Другая программа вправе выбрать свои XML-префиксы при сохранении.
        deck = rewrite_ooxml(data, 'ppt/slides/slide2.xml',
                             lambda xml: ET.tostring(ET.fromstring(xml)))
        view = self.engine.libs()[4]
        pending = list(self.engine.open_viz(deck).pages[1].scene().items)
        titles, images = [], []
        while pending:
            item = pending.pop()
            if isinstance(item, view.Group):
                pending.extend(item.children)
            elif isinstance(item, view.TextRun):
                titles.append(item.text)
            elif isinstance(item, view.Image):
                images.append(item.data)
        self.assertIn('Chart 39', titles)
        self.assertEqual(images, [pixel])

    async def test_chart_formulas_match_the_cached_data_in_the_embedded_sheet(self):
        for kind in ('bar', 'line', 'pie'):
            with self.subTest(kind=kind):
                series = []
                for i in range(27 if kind != 'pie' else 1):
                    points = [('shared', i)] if i % 2 == 0 else [('X', i), ('Y', i + 1)]
                    rows = ''.join(f'<point cat="{cat}" val="{val}"/>' for cat, val in points)
                    series.append(f'<series name="Series {i}">{rows}</series>')
                data = self.engine.create('<presentation><slide><chart type="' + kind + '">'
                                          + ''.join(series) + '</chart></slide></presentation>',
                                          to='pptx', markup='html')
                with zipfile.ZipFile(io.BytesIO(data)) as package:
                    chart = ET.fromstring(package.read('ppt/charts/chart1.xml'))
                    book = next(name for name in package.namelist() if name.endswith('.xlsx'))
                    with zipfile.ZipFile(io.BytesIO(package.read(book))) as embedded:
                        workbook = ET.fromstring(embedded.read('xl/workbook.xml'))
                        sheet_name = workbook.find('.//{*}sheet').attrib['name']
                        sheet = ET.fromstring(embedded.read('xl/worksheets/sheet1.xml'))
                cells = {c.attrib['r']: ''.join(c.itertext()) for c in sheet.findall('.//{*}c')}
                for ser in chart.findall('.//{*}ser'):
                    for key in ('tx', 'cat', 'val'):
                        ref = ser.find('{*}' + key)[0]
                        owner, addresses = ref.findtext('{*}f').split('!')
                        self.assertEqual(owner, sheet_name)
                        start, _, end = addresses.replace('$', '').partition(':')
                        col = start.rstrip('0123456789')
                        first = int(start[len(col):])
                        last = int(end[len(col):]) if end else first
                        expected = [cells[f'{col}{row}'] for row in range(first, last + 1)]
                        cached = [pt.text for pt in ref.findall('.//{*}pt/{*}v')]
                        self.assertEqual(cached, expected)

    async def test_office_svg_writes_visible_png_at_placement_size(self):
        picture = self.attachment(SVG, NAME, 'image/svg+xml')
        for fmt in LAYOUT:
            with self.subTest(format=fmt):
                made, = await self.answer('create_document', content=markup(fmt), format=fmt, objects=(picture,))
                data = await self.body(made)
                with zipfile.ZipFile(io.BytesIO(data)) as package:
                    media = [part for part in package.namelist() if '/media/' in part]
                    self.assertEqual(len(media), 1, media)
                    self.assertTrue(media[0].endswith('.png'), media)
                    frame = self._png(package.read(media[0]))
                    for part in package.namelist():
                        if part.endswith(('.xml', '.rels')):
                            ET.fromstring(package.read(part))
                self.assertEqual((frame.width, frame.height), (200, 100))
                self.assertEqual(frame.data[3], 0)
                left = (20 + 50 * frame.width) * 4
                right = (180 + 50 * frame.width) * 4
                self.assertEqual(frame.data[left + 3], 153)
                self.assertGreater(frame.data[left + 2], frame.data[left])
                self.assertGreater(frame.data[right], frame.data[right + 2])

                view, = await self.answer('render_page', file_path=(made,), page='1', format='png')
                pixels = self._png(await self.body(view)).data
                self.assertTrue(any(abs(blue - red) > 32 for blue, red in zip(pixels[0::4], pixels[2::4])))

    async def test_vector_picture_keeps_original_and_useful_fallback(self):
        for fmt in LAYOUT:
            with self.subTest(format=fmt):
                data = self.engine.create(markup(fmt, vector=True), to=fmt, markup='html', images={NAME: SVG})
                with zipfile.ZipFile(io.BytesIO(data)) as package:
                    media = {part.rsplit('.', 1)[-1]: package.read(part)
                             for part in package.namelist() if '/media/' in part}
                    self.assertTrue(any(b'svgBlip' in package.read(part) for part in package.namelist()
                                        if part.endswith('.xml')))
                self.assertEqual(media['svg'], SVG)
                self.assertGreater(max(self._png(media['png']).data[3::4]), 0)
                self.assertIn('data:image/svg+xml', self.engine.open_viz(data).pages[0].svg())

    async def test_legacy_header_resolves_svg_and_fallback_from_header_part(self):
        docx = self.engine.create(markup('docx', vector=True) + '<p>Body</p>', to='docx', markup='html',
                                  images={NAME: SVG})
        microimg = importlib.import_module('modules.documents.lib.microimg')
        canvas = microimg.Canvas(1, 1, 'bgra8')
        transparent = microimg.encode_png(canvas.to_frame())
        legacy = header_picture(docx, transparent, 'header.asset')
        page = self.engine.open_viz(legacy).pages[0]
        self.assertIn('data:image/svg+xml', page.svg())
        pixels = page.render(48).bgra
        self.assertTrue(any(abs(b - r) > 32 for b, r in zip(pixels[0::4], pixels[2::4])))

        with zipfile.ZipFile(io.BytesIO(docx)) as package:
            png = package.read('word/media/image1.png')
        missing_vector = header_picture(docx, png, 'unavailable.svg')
        page = self.engine.open_viz(missing_vector).pages[0]
        self.assertIn('data:image/png', page.svg())
        self.assertNotIn('data:image/svg+xml', page.svg())

    async def test_attachment_names_and_payload_live_outside_generator_structure(self):
        microimg = importlib.import_module('modules.documents.lib.microimg')
        canvas = microimg.Canvas(4, 2, 'bgra8')
        png = microimg.encode_png(canvas.to_frame())
        comment = b'Comment\x00' + b'A' * (1024 * 1024 + 256)
        tag = b'tEXt' + comment
        png = png[:-12] + struct.pack('>I', len(comment)) + tag + struct.pack('>I', zlib.crc32(tag)) + png[-12:]
        file_name = 'Схема  цеха.png'
        first = self.attachment(png, file_name, None)
        source = markup('docx', file_name)
        made, = await self.answer('create_document', content=source, format='docx', objects=(first, first))
        self.assertIsInstance(made, BinaryChunk, made)
        with zipfile.ZipFile(io.BytesIO(await self.body(made))) as package:
            self.assertEqual(package.read('word/media/image1.png'), png)

        second = self.attachment(png, file_name, 'image/png')
        refused = await self.text('create_document', content=source, format='docx', objects=(first, second))
        self.assertIn(file_name, refused)
        self.assertIn('two different attachments', refused)

        settings = importlib.import_module('modules.documents.state').SETTINGS.create
        with patch.object(settings, 'max_attachment_bytes', len(png) - 1):
            refused = await self.text('create_document', content=source, format='docx', objects=(first,))
        self.assertIn('exceed', refused)
        self.assertIn(str(len(png) - 1), refused)

    async def test_picture_refusals_name_the_image_and_cause(self):
        wrong = self.attachment(b'invalid SVG', NAME, 'image/svg+xml')
        refused = await self.text('create_document', content=markup('docx'), format='docx', objects=(wrong,))
        self.assertIn(NAME, refused)
        self.assertIn('image format', refused)
        wrong = self.attachment(SVG.replace(b'</svg>', b''), NAME, 'image/svg+xml')
        refused = await self.text('create_document', content=markup('docx'), format='docx', objects=(wrong,))
        self.assertIn(NAME, refused)
        self.assertIn('unclosed tags', refused)
        picture = self.attachment(SVG, NAME, 'image/svg+xml')
        refused = await self.text('create_document', content=markup('pptx').replace('height:36pt', ''), format='pptx',
                                  objects=(picture,))
        self.assertIn(NAME, refused)
        self.assertIn('left, top, width and height', refused)
