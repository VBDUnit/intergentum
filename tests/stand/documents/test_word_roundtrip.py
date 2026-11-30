# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Правка исходного пакета Word и повторное открытие оформленных блоков."""
import io
import xml.etree.ElementTree as ET
import zipfile

from kernel.entities.chunks import BinaryChunk
from kernel.entities.identifiers import ChunkId, new_identifier_with_custom_tail
from tests.stand.documents._support import DOCX, DocumentsStandCase

W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
OPC = 'http://schemas.openxmlformats.org/package/2006/relationships'
CT = 'http://schemas.openxmlformats.org/package/2006/content-types'
NS = {'w': W, 'r': R, 'opc': OPC}
VAL = f'{{{W}}}val'
URL = 'https://example.org/guide'


def archived(parts):
    result = io.BytesIO()
    with zipfile.ZipFile(result, 'w', zipfile.ZIP_DEFLATED) as package:
        for name, content in parts.items():
            package.writestr(name, content)
    return result.getvalue()


def unpacked(data):
    with zipfile.ZipFile(io.BytesIO(data)) as package:
        return {name: package.read(name) for name in package.namelist()}


def xml(parts, name):
    return ET.fromstring(parts[name])


def paragraph_text(node):
    return ''.join(child.text or '' for child in node.findall('.//w:t', NS))


def original_docx():
    """Независимый пакет. У стилей свои имена, у колонтитула свой каталог."""
    section = ('<wx:sectPr><wx:footerReference wx:type="default" link:id="rId2"/>'
               '<wx:pgSz wx:w="11906" wx:h="16838"/>'
               '<wx:pgMar wx:top="1440" wx:bottom="1440" wx:left="1440" wx:right="1440"'
               ' wx:header="720" wx:footer="720" wx:gutter="0"/></wx:sectPr>')
    prefix = f'xmlns:wx="{W}" xmlns:link="{R}"'
    updated = f'<wx:document {prefix}><wx:body>'
    head = '<wx:p><wx:pPr><wx:pStyle wx:val="HouseTitle"/></wx:pPr><wx:r><wx:t>'
    plain = '<wx:p><wx:r><wx:t>'
    end = '</wx:t></wx:r></wx:p>'
    updated += (head + 'Overview' + end
                + '<wx:p><wx:r><wx:rPr><wx:b/></wx:rPr><wx:t xml:space="preserve">Alpha </wx:t></wx:r>'
                  '<wx:r><wx:rPr><wx:i/></wx:rPr><wx:t>Beta</wx:t></wx:r>'
                  '<wx:r><wx:t xml:space="preserve"> remains</wx:t></wx:r></wx:p>'
                  '<wx:p><wx:r><wx:t xml:space="preserve">Use </wx:t></wx:r>'
                  '<wx:hyperlink link:id="rId3"><wx:r><wx:t xml:space="preserve">Review </wx:t></wx:r>'
                  '<wx:r><wx:t>Guide</wx:t></wx:r></wx:hyperlink>'
                  '<wx:r><wx:t xml:space="preserve"> today</wx:t></wx:r></wx:p>'
                + f'<wx:p><wx:pPr>{section}</wx:pPr><wx:r><wx:t>End of first section</wx:t></wx:r></wx:p>'
                + head + 'Next chapter' + end + plain + 'Section two' + end
                + '<wx:p><wx:pPr><wx:sectPr/></wx:pPr></wx:p>'
                + plain + 'Section three' + end + '<wx:sectPr/></wx:body></wx:document>')
    styles = (f'<wx:styles xmlns:wx="{W}"><wx:style wx:type="paragraph" wx:default="1" wx:styleId="HouseBody">'
              '<wx:name wx:val="Normal"/><wx:rPr><wx:sz wx:val="26"/></wx:rPr></wx:style>'
              '<wx:style wx:type="paragraph" wx:styleId="HouseTitle"><wx:name wx:val="Company headline"/>'
              '<wx:basedOn wx:val="HouseBody"/><wx:pPr><wx:ind wx:hanging="80"/><wx:outlineLvl wx:val="0"/></wx:pPr>'
              '<wx:rPr><wx:b/><wx:color wx:val="176044"/><wx:sz wx:val="34"/></wx:rPr></wx:style>'
              '</wx:styles>')
    override = 'application/vnd.openxmlformats-officedocument.wordprocessingml.'
    return {
        '[Content_Types].xml': (
            f'<Types xmlns="{CT}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
            'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
            f'<Override PartName="/word/document.xml" ContentType="{override}document.main+xml"/>'
            f'<Override PartName="/word/styles.xml" ContentType="{override}styles+xml"/>'
            f'<Override PartName="/word/bands/numbers.xml" ContentType="{override}footer+xml"/></Types>'),
        '_rels/.rels': (f'<Relationships xmlns="{OPC}"><Relationship Id="rId1" Type="{R}/officeDocument" '
                        'Target="word/document.xml"/></Relationships>'),
        'word/document.xml': updated,
        'word/styles.xml': styles,
        'word/_rels/document.xml.rels': (
            f'<Relationships xmlns="{OPC}"><Relationship Id="rId1" Type="{R}/styles" Target="styles.xml"/>'
            f'<Relationship Id="rId2" Type="{R}/footer" Target="bands/numbers.xml"/>'
            f'<Relationship Id="rId3" Type="{R}/hyperlink" TargetMode="External" Target="{URL}"/>'
            '</Relationships>'),
        'word/bands/numbers.xml': (
            f'<wx:ftr {prefix}><wx:p><wx:hyperlink link:id="rId1"><wx:r>'
            '<wx:t>Number</wx:t></wx:r></wx:hyperlink><wx:r><wx:t xml:space="preserve"> </wx:t></wx:r>'
            '<wx:fldSimple wx:instr=" PAGE "><wx:r><wx:rPr><wx:i/></wx:rPr><wx:t>1</wx:t></wx:r></wx:fldSimple>'
            '</wx:p></wx:ftr>'),
        'word/bands/_rels/numbers.xml.rels': (
            f'<Relationships xmlns="{OPC}"><Relationship Id="rId1" Type="{R}/hyperlink" '
            f'TargetMode="External" Target="{URL}"/></Relationships>'),
        'customXml/item1.xml': '<record untouched="true"/>',
    }


class WordRoundtripStand(DocumentsStandCase):
    async def edit(self, data, address, content='', **kwargs):
        chunk = self.chunk(data, DOCX, 'docx')
        result = await self.answer('edit_document', file_path=(chunk,), at=address, content=content, **kwargs)
        self.assertIsInstance(result[-1], BinaryChunk, result)
        return await self.body(result[-1])

    def scene_words(self, data):
        view = self.engine.libs()[4]
        return [{run.text.strip(): run for run in page.scene().items
                 if isinstance(run, view.TextRun) and run.text.strip()} for page in view.open(data).pages]

    async def test_insert_at_real_heading_preserves_the_native_parts_and_section_order(self):
        source = archived(original_docx())
        start = unpacked(source)
        data = await self.edit(
            source, 'after-heading:Overview',
            '# Appendix\n\n[Proof](https://example.org/proof).\n\n'
            '| Check | Value |\n| --- | --- |\n| Verified | 42 |\n\n1. Record')
        parts = unpacked(data)
        for name in ('_rels/.rels', 'word/styles.xml', 'word/bands/numbers.xml',
                     'word/bands/_rels/numbers.xml.rels', 'customXml/item1.xml'):
            self.assertEqual(parts[name], start[name])
        body = xml(parts, 'word/document.xml').find('w:body', NS)
        blocks = list(body)
        self.assertEqual([paragraph_text(block) for block in blocks],
                         ['Overview', 'Alpha Beta remains', 'Use Review Guide today',
                          'End of first section', 'Appendix', 'Proof.', 'CheckValueVerified42', 'Record',
                          '', 'Next chapter', 'Section two', '', 'Section three', ''])
        self.assertEqual(blocks[4].find('w:pPr/w:pStyle', NS).get(VAL), 'HouseTitle')
        self.assertIsNotNone(blocks[8].find('w:pPr/w:sectPr/w:footerReference', NS))
        self.assertIsNotNone(blocks[6].find('w:tr/w:trPr/w:tblHeader', NS))
        self.assertIsNotNone(blocks[7].find('w:pPr/w:numPr/w:numId', NS))
        rels = {node.get('Id'): node.get('Target') for node in xml(parts, 'word/_rels/document.xml.rels')}
        self.assertEqual(rels['rId3'], URL)
        self.assertEqual(rels[blocks[5].find('w:hyperlink', NS).get(f'{{{R}}}id')], 'https://example.org/proof')
        pages = self.scene_words(data)
        self.assertEqual(len(pages), 3)
        self.assertEqual(pages[0]['Appendix'].size, 17)
        self.assertEqual(pages[0]['Appendix'].color, (23, 96, 68))
        self.assertIn('Verified', pages[0])
        self.assertTrue(all(str(i) in page for i, page in enumerate(pages, 1)))

    async def test_replacement_preserves_links_and_styles_and_refuses_crossing_a_boundary(self):
        original = archived(original_docx())
        data = await self.edit(original, 'text:Alpha Beta', 'Updated')
        data = await self.edit(data, 'text:Review Guide', 'New guide')
        parts = unpacked(data)
        root = xml(parts, 'word/document.xml')
        paragraphs = root.findall('w:body/w:p', NS)
        self.assertEqual(paragraph_text(paragraphs[1]), 'Updated remains')
        self.assertIsNotNone(paragraphs[1].find('w:r/w:rPr/w:b', NS))
        self.assertEqual(paragraphs[1].findall('w:r', NS)[-1].findtext('w:t', namespaces=NS), ' remains')
        link = paragraphs[2].find('w:hyperlink', NS)
        self.assertEqual(paragraph_text(link), 'New guide')
        self.assertEqual(link.get(f'{{{R}}}id'), 'rId3')
        self.assertEqual(parts['word/_rels/document.xml.rels'], unpacked(original)['word/_rels/document.xml.rels'])
        chunk = self.chunk(data, DOCX, 'docx')
        for address in ('text:Use New guide', 'text:Number 1'):
            with self.subTest(address=address):
                (refusal,) = await self.answer('edit_document', file_path=(chunk,), at=address, content='Replacement')
                self.assertIn(address, refusal.text)
                self.assertIn('hyperlink, field or inline object', refusal.text)
        self.assertEqual(await self.body(chunk), data)

    async def test_duplicate_heading_reports_paragraph_choices_and_accepts_the_chosen_address(self):
        parts = original_docx()
        parts['word/document.xml'] = parts['word/document.xml'].replace('Next chapter', 'Overview')
        source = archived(parts)
        chunk = self.chunk(source, DOCX, 'docx')
        (refusal,) = await self.answer('edit_document', file_path=(chunk,), at='after-heading:Overview',
                                       content='New paragraph')
        self.assertIn('after-paragraph:1', refusal.text)
        self.assertIn('after-paragraph:5', refusal.text)
        data = await self.edit(source, 'after-paragraph:5', 'New paragraph')
        pages = self.scene_words(data)
        self.assertNotIn('New paragraph', pages[0])
        self.assertIn('New paragraph', pages[1])

    async def test_footer_edit_is_scoped_and_page_field_retains_its_relationships(self):
        original = archived(original_docx())
        styled = await self.edit(original, 'page-number:footer:2:default', 'font-size:18pt;color:#176044')
        parts = unpacked(styled)
        self.assertEqual(parts['word/bands/numbers.xml'], unpacked(original)['word/bands/numbers.xml'])
        field = xml(parts, 'word/footer1.xml')
        self.assertIsNone(field.find('.//w:fldSimple', NS))
        for run in field.findall('.//w:r', NS):
            if any(part.tag in (f'{{{W}}}fldChar', f'{{{W}}}instrText') for part in run):
                self.assertEqual(run.find('w:rPr/w:sz', NS).get(VAL), '36')
        new_scope = xml(parts, 'word/_rels/footer1.xml.rels')
        self.assertEqual(new_scope[0].get('Target'), URL)
        pages = self.scene_words(styled)
        self.assertEqual(len(pages), 3)
        self.assertEqual(pages[1]['2'].size, 18)
        self.assertTrue(pages[1]['2'].font.italic)
        self.assertEqual(pages[1]['2'].color, (23, 96, 68))
        self.assertNotEqual(pages[0]['1'].size, pages[1]['2'].size)
        self.assertEqual(pages[0]['1'].size, pages[2]['3'].size)
        blank = await self.edit(styled, 'footer:2:default')
        pages = self.scene_words(blank)
        self.assertIn('Number', pages[0])
        self.assertNotIn('Number', pages[1])
        self.assertIn('Number', pages[2])
        bordered = await self.edit(blank, 'paragraph-border:1', 'border-bottom:1pt solid #176044')
        outline = xml(unpacked(bordered), 'word/document.xml')
        first = outline.find('w:body/w:p/w:pPr', NS)
        self.assertEqual(first.find('w:pStyle', NS).get(VAL), 'HouseTitle')
        self.assertEqual(first.find('w:pBdr/w:bottom', NS).get(f'{{{W}}}color'), '176044')

    async def test_enabling_a_local_even_variant_keeps_other_even_pages(self):
        original = archived(original_docx())
        data = await self.edit(original, 'header:2:even', '<p>Even header</p>')
        words = self.scene_words(data)
        self.assertIn('Even header', words[1])
        self.assertTrue(all(str(i) in page for i, page in enumerate(words, 1)))

    async def test_mixed_header_and_footer_use_flow_order_and_the_current_page_number(self):
        svg = (b'<svg xmlns="http://www.w3.org/2000/svg" width="48" height="24">'
               b'<rect width="48" height="24" fill="#176044"/></svg>')
        identity = new_identifier_with_custom_tail(ChunkId, 'Word logo')
        picture = self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(
            svg, type_hint='image/svg+xml', extension='svg', identifier=identity)
        content = ('<document><style>.number {font-family:Georgia;color:#176044;font-size:18pt;'
                   'font-style:italic;text-decoration:underline;letter-spacing:1pt}</style>'
                   '<header><p>Before logo</p><table style="width:50%;border:1pt solid #176044">'
                   '<tr><td><img src="Word logo.svg" style="width:36pt;height:18pt"/></td><td>Logo cell</td></tr>'
                   '</table><p>After logo</p></header>'
                   '<footer><p>Before number</p><table><tr><td><span class="number"><page/></span></td>'
                   '</tr></table><p>After number</p></footer>'
                   '<section><p>Introduction</p><page/><p>Second page</p></section>'
                   '<section><header type="first">Local first</header><footer type="first"/>'
                   '<p>Third page</p><page/><p>Fourth page</p></section></document>')
        made, = await self.answer('create_document', content=content, format='docx', objects=(picture,))
        data = await self.body(made)
        parts = unpacked(data)
        header = xml(parts, 'word/header1.xml')
        self.assertEqual(header.find('w:tbl/w:tblPr/w:tblW', NS).get(f'{{{W}}}w'), '2500')
        self.assertTrue(xml(parts, 'word/_rels/header1.xml.rels')[0].get('Target').endswith('.png'))
        footer = xml(parts, 'word/footer1.xml')
        run = next(run for run in footer.findall('.//w:r', NS) if run.findtext('w:t', namespaces=NS) == '1')
        self.assertEqual(run.find('w:rPr/w:spacing', NS).get(VAL), '20')
        self.assertEqual(run.find('w:rPr/w:u', NS).get(VAL), 'single')
        pages = self.scene_words(data)
        self.assertEqual(len(pages), 4)
        for page, number in ((pages[0], '1'), (pages[1], '2'), (pages[3], '4')):
            self.assertLess(page['Before logo'].baseline, page['Logo cell'].baseline)
            self.assertLess(page['Logo cell'].baseline, page['After logo'].baseline)
            self.assertLess(page['Before number'].baseline, page[number].baseline)
            self.assertLess(page[number].baseline, page['After number'].baseline)
            self.assertEqual(page[number].size, 18)
            self.assertTrue(page[number].font.italic)
            self.assertEqual(page[number].color, (23, 96, 68))
        self.assertIn('Local first', pages[2])
        self.assertNotIn('Before number', pages[2])
        self.assertIn('data:image/png', self.engine.open_viz(data).pages[0].svg())

    async def test_word_reports_the_actual_target_and_only_the_lost_properties(self):
        content = ('<document><style>.number {letter-spacing:50%;color:#176044}'
                   '.body {line-height:0;text-indent:10%;font-family:Georgia}</style>'
                   '<footer><span class="number"><page/></span></footer><p class="body">Body</p></document>')
        note, made = await self.answer('create_document', content=content, format='docx')
        self.assertIsInstance(made, BinaryChunk)
        self.assertEqual(note.text.count('style letter-spacing'), 1)
        self.assertIn('letter-spacing (class-rule) on PAGE field', note.text)
        self.assertIn('line-height (class-rule) on paragraph', note.text)
        self.assertIn('text-indent (class-rule) on paragraph', note.text)
        self.assertNotIn('style color', note.text)
        self.assertNotIn('style font-family', note.text)
        self.assertEqual(self.scene_words(await self.body(made))[0]['1'].color, (23, 96, 68))

    def test_tall_page_bands_change_where_body_breaks(self):
        body_labels = [f'Row {i:03d}' for i in range(1, 96)]
        body = ''.join(f'<p>{label}</p>' for label in body_labels)
        bands = ('<header><p>Normal heading</p></header><header type="even"><p>Even heading</p></header>'
                 '<footer><p>Total <page/></p></footer><footer type="even"><p>Even footer</p></footer>')
        first_label = '<p>First heading</p>'
        footer = '<footer type="first"><p>First footer</p>{}</footer>'
        variants = '<header type="first">{}{}</header>'
        header_rows = ''.join(f'<p>Heading line {i}</p>' for i in range(1, 7))
        footer_rows = ''.join(f'<p>Footer line {i}</p>' for i in range(1, 7))

        def make(header_extra, footer_extra):
            source = ('<document>' + bands + variants.format(first_label, header_extra)
                      + footer.format(footer_extra) + body + '</document>')
            parts = unpacked(self.engine.create(source, to='docx', markup='html'))
            parts['word/footer1.xml'] = parts['word/footer1.xml'].replace(b'> PAGE <', b'> NUMPAGES <')
            return self.scene_words(archived(parts))

        control = make('', '')
        pages = make(header_rows, footer_rows)
        first_body = [run for text, run in pages[0].items() if text.startswith('Row ')]
        control_count = sum(text.startswith('Row ') for text in control[0])
        for upper, lower in ((header_rows, ''), ('', footer_rows)):
            isolated = make(upper, lower)
            self.assertLess(sum(text.startswith('Row ') for text in isolated[0]), control_count)
        self.assertLess(len(first_body), control_count)
        self.assertLess(pages[0]['Heading line 6'].baseline, first_body[0].baseline)
        self.assertLess(first_body[-1].baseline, pages[0]['First footer'].baseline)
        self.assertEqual([text for page in pages for text in page if text.startswith('Row ')], body_labels)
        self.assertIn('Even heading', pages[1])
        self.assertIn('Even footer', pages[1])
        self.assertNotIn('First heading', pages[1])
        self.assertIn('Normal heading', pages[2])
        self.assertIn(str(len(pages)), pages[2])
        self.assertLess(next(run.baseline for text, run in pages[1].items() if text.startswith('Row ')),
                        first_body[0].baseline)
