# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Контракт общего пакета Office на файлах, собранных независимо от писателя."""
import io
import posixpath
import zipfile
from xml.etree import ElementTree as ET

from tests.stand.documents._support import DOCX, PPTX, XLSX, DocumentsStandCase

TYPES = 'http://schemas.openxmlformats.org/package/2006/content-types'
RELS = 'http://schemas.openxmlformats.org/package/2006/relationships'
OFFICE = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
WORD = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
MAIN = {fmt: mime + '.main+xml' for fmt, mime in [('docx', DOCX), ('xlsx', XLSX), ('pptx', PPTX)]}
HEADER = 'application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml'


def archive(parts):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as package:
        for name, value in parts.items():
            package.writestr(name, value)
    return out.getvalue()


def members(raw):
    with zipfile.ZipFile(io.BytesIO(raw)) as package:
        return {name: package.read(name) for name in package.namelist()}


def fixture(fmt='docx', main='office/main.xml'):
    rel_dir = posixpath.join(posixpath.dirname(main), '_rels')
    rel_file = posixpath.join(rel_dir, posixpath.basename(main) + '.rels')
    header = posixpath.join(posixpath.dirname(main), 'top.xml')
    xml = {'docx': f'<word:document xmlns:word="{WORD}" xmlns:r="{OFFICE}"><word:body>'
                   '<word:p><word:r><word:t>Original</word:t></word:r></word:p>'
                   '<word:sectPr><word:headerReference word:type="default" r:id="rId1"/>'
                   '</word:sectPr></word:body></word:document>',
           'xlsx': '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheets/></workbook>',
           'pptx': '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"/>'}
    return archive({
        '[Content_Types].xml': f"<c:Types xmlns:c='{TYPES}' xmlns:e='urn:test'><c:Default Extension='xml' "
                               f"ContentType='application/xml'/><c:Override PartName='/{main}' "
                               f"ContentType='{MAIN[fmt]}'/><c:Override PartName='/{header}' "
                               f"ContentType='{HEADER}' e:keep='yes'/></c:Types>",
        '_rels/.rels': f"<q:Relationships xmlns:q='{RELS}'><q:Relationship Id='rId1' "
                       f"Type='{OFFICE}/officeDocument' Target='{main}'/></q:Relationships>",
        main: xml[fmt], header: f'<w:hdr xmlns:w="{WORD}"/>',
        rel_file: f"<q:Relationships xmlns:q='{RELS}' xmlns:e='urn:test'><q:Relationship Id='rId1' "
                  f"Type='{OFFICE}/header' Target='top.xml' e:keep='yes'/></q:Relationships>",
        'other/extension.bin': b'opaque',
    })


class OfficePackageTest(DocumentsStandCase):
    def test_recognition_uses_relationship_and_type(self):
        for fmt in MAIN:
            for main in ('main.xml', 'office/main.xml'):
                with self.subTest(fmt=fmt, main=main):
                    raw = fixture(fmt, main)
                    lib = self.engine.libs()[1]
                    package = lib.unpack(raw, lib.Budget(lib.DEFAULT))
                    self.assertEqual(package.main_document(), main)
                    self.assertEqual(package.format(), fmt)
                    self.assertEqual(self.engine.open_viz(raw).format, fmt)
                    self.assertEqual(package.rels_of(main)[0][0], 'rId1')
                    self.assertEqual(members(package.to_bytes()), members(raw))

    def test_edit_preserves_metadata_of_an_existing_header(self):
        main = 'document.xml'
        raw = fixture(main=main)
        step = dict(op='set_header_footer', section=1, kind='footer', variant='default',
                    markup='html', content='<p>New footer</p>')
        changed = members(self.engine.edit(raw, [step])[0])
        before = members(raw)
        for stable in ('top.xml', '_rels/.rels', 'other/extension.bin'):
            self.assertEqual(changed[stable], before[stable])
        types = ET.fromstring(changed['[Content_Types].xml'])
        header = next(node for node in types if node.get('PartName') == '/top.xml')
        self.assertEqual(header.get('ContentType'), HEADER)
        self.assertEqual(header.get('{urn:test}keep'), 'yes')
        links = {node.get('Id'): node for node in ET.fromstring(changed['_rels/document.xml.rels'])}
        self.assertEqual(links['rId1'].get('Type'), OFFICE + '/header')
        self.assertEqual(links['rId1'].get('{urn:test}keep'), 'yes')
        rid = ET.fromstring(changed[main]).find('.//{*}footerReference').get('{' + OFFICE + '}id')
        self.assertIn(b'New footer', changed[links[rid].get('Target')])

    def test_moving_a_paragraph_preserves_the_final_section_properties(self):
        part = 'word/document.xml'
        original = self.engine.create('<p>Only</p>', markup='html', to='docx')
        same = self.engine.edit(original, [dict(op='move_paragraph', **{'from': 0, 'to': 0})])[0]
        self.assertEqual(members(same)[part], members(original)[part])
        two = self.engine.create('<p>One</p><p>Two</p>', markup='html', to='docx')
        moved = self.engine.edit(two, [dict(op='move_paragraph', **{'from': 0, 'to': 1})])[0]
        body = ET.fromstring(members(moved)[part]).find('{*}body')
        self.assertEqual(body[-1].tag, '{' + WORD + '}sectPr')
        self.assertEqual([p.findtext('.//{*}t') for p in body.findall('{*}p')], ['Two', 'One'])

    def test_fragment_commits_scope_and_tree_together(self):
        main = 'document.xml'
        raw = fixture(main=main)
        lib = self.engine.libs()[1]
        package = lib.unpack(raw, lib.Budget(lib.DEFAULT))
        stable = package.current_tree(main)
        graph = package.new_fragment()
        graph.add_part('new.xml', 'application/xml', '<extra/>')
        graph.add_rel(main, 'rId2', OFFICE + '/image', 'new.xml')
        graph.add_rel(main, 'rId3', OFFICE + '/hyperlink', 'https://example.org/a?x=1&y=2', 'External')
        tree = package.xml_tree(main)
        ref = next(tree.iter_ns(WORD, 'headerReference'))
        ref.set('r:id', 'missing')
        with self.assertRaisesRegex(lib.MalformedError, 'missing.*document.xml'):
            package.attach_fragment(graph, {main: tree})
        self.assertIs(package.current_tree(main), stable)
        self.assertEqual(members(package.to_bytes()), members(raw))
        ref.set('r:id', 'rId1')
        package.attach_fragment(graph, {main: tree})
        self.assertIs(package.current_tree(main), tree)
        with self.assertRaisesRegex(lib.MalformedError, 'still referenced'):
            package.remove_part('new.xml')
        self.assertEqual(package.rels_of(main)[-1][-2:], ('https://example.org/a?x=1&y=2', 'External'))
        package.remove_part('new.xml', (main, 'rId2'))
        self.assertFalse(package.has_part('new.xml'))
        self.assertEqual(package.rels_of(main)[0][0], 'rId1')

    def test_expanded_attribute_names_and_rebinding(self):
        lib = self.engine.libs()[1]
        budget = lib.Budget(lib.DEFAULT)
        root = lib.parse('<t xmlns:a="urn:a" xmlns:b="urn:b" a:id="1" b:id="2">'
                         '<s xmlns:a="urn:b" a:id="3"/></t>', budget).first_element()
        child = root.elements()[0]
        self.assertEqual(root.get_ns('urn:a', 'id'), '1')
        self.assertEqual(child.get_ns('urn:b', 'id'), '3')
        child.set(child.qualified_name('urn:b', 'id', 'b', attribute=True), '4')
        child.set(child.qualified_name('urn:new', 'id', None, attribute=True), '5')
        result = ET.fromstring(lib.serialize(root))[0]
        self.assertEqual(result.attrib, {'{urn:b}id': '4', '{urn:new}id': '5'})
        child.set('xmlns:a', 'urn:other')
        self.assertEqual(child.get_ns('urn:other', 'id'), '4')

    def test_existing_office_content_survives_relocated_parts(self):
        for fmt, folder, markup in (
            ('docx', 'word', '<p>TextMarker</p>'),
            ('pptx', 'ppt', '<presentation><slide><p>TextMarker</p></slide></presentation>'),
            ('xlsx', 'xl', '<workbook><sheet name="Data"><table><tr><td>TextMarker</td></tr></table></sheet></workbook>'),
        ):
            with self.subTest(fmt=fmt):
                data = self.engine.create(markup, markup='html', to=fmt)
                before = members(data)
                moved = {}
                for name, value in before.items():
                    key = 'office/' + name[len(folder) + 1:] if name.startswith(folder + '/') else name
                    if name in ('_rels/.rels', '[Content_Types].xml'):
                        value = value.replace((folder + '/').encode(), b'office/')
                    moved[key] = value
                relocated = archive(moved)
                self.assertIn('TextMarker', self.engine.read(relocated)['text'])
                old_svg = self.engine.render(data, pages='1', out='svg')[0][0][0]
                new_svg = self.engine.render(relocated, pages='1', out='svg')[0][0][0]
                self.assertEqual(new_svg, old_svg)
                self.assertIn(b'TextMarker', new_svg)

    def test_literal_layout_name_round_trips_and_selects_the_right_part(self):
        raw = self.engine.create('<presentation><slide><p>first</p></slide></presentation>', markup='html', to='pptx')
        source = members(raw)
        layouts = [k for k in source if k.startswith('ppt/slideLayouts/') and k.endswith('.xml')]
        names = ('Research &amp; Design', 'Research & Design')
        for path, name in zip(layouts, names):
            root = ET.fromstring(source[path])
            root.find('{*}cSld').set('name', name)
            source[path] = ET.tostring(root, encoding='utf-8')
        for name, wanted in zip(names, layouts):
            with self.subTest(name=name):
                output = self.engine.edit(archive(source), [dict(op='append_slide', layout=name, content='<p>next</p>')])[0]
                result = members(output)
                changed = next(k for k in result.keys() - source.keys() if k.startswith('ppt/slides/_rels/'))
                link = next(rel for rel in ET.fromstring(result[changed]) if rel.get('Type') == OFFICE + '/slideLayout')
                self.assertEqual(posixpath.normpath(posixpath.join('ppt/slides', link.get('Target'))), wanted)

    def test_short_cell_address_uses_first_visible_sheet_even_if_empty(self):
        raw = self.engine.create('<workbook><sheet name="Hidden"/><sheet name="Empty"/>'
                                 '<sheet name="Active"><p>Text</p></sheet></workbook>', markup='html', to='xlsx')
        parts = members(raw)
        book = ET.fromstring(parts['xl/workbook.xml'])
        book.find('.//{*}sheet').set('state', 'hidden')
        parts['xl/workbook.xml'] = ET.tostring(book)
        result = self.engine.edit(archive(parts), [dict(op='set_cell', sheet='', cell='B2', value=7)])
        self.assertIn('Empty!B2', result[2])
        changed = members(result[0])
        self.assertEqual(parts['xl/workbook.xml'], changed['xl/workbook.xml'])
        self.assertEqual(ET.fromstring(changed['xl/worksheets/sheet2.xml']).find('.//{*}c[@r="B2"]/{*}v').text, '7')
