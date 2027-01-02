# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Две двери модуля документов к своим библиотекам (навык content-modules §10): команды оболочки
(`.safe_shell/codes.py` — `qrencode`, `zbarimg`) и фасады TyphonHeavy (`.facades/` — документы, matplotlib, коды)
находятся в служебных подпапках модуля и работают над копиями либ модуля.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import io
import os
import re
import shutil
import tempfile
import unittest
import zipfile
from base64 import b64decode
from xml.etree import ElementTree as ET

from tests._support.module_packages import load_modules
from tests.base import ROOT
from tests.stand.documents.test_tools import _positioned_pdf, _two_columns_pdf
from tests.stand.safe_shell import _support as shell_support
from tests.stand.safe_shell._support import ShellStandCase
from tests.stand.typhon_heavy import _support as heavy_support
from tests.stand.typhon_heavy._support import HeavyStandCase

DOCUMENTS = 'documents'
_SETS = {}


def module_set(owner, extra=()):
    """Папка набора с копиями модуля-двери (`safe_shell` или `typhon_heavy`) и модуля документов."""
    key = (owner, extra)
    if key not in _SETS:
        import atexit
        folder = tempfile.mkdtemp(prefix=f'fmaos-documents-{owner}-')
        atexit.register(shutil.rmtree, folder, True)
        for name in (owner, DOCUMENTS, *extra):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SETS[key] = folder
    return _SETS[key]


class ShellDoorTest(ShellStandCase):
    async def asyncSetUp(self):
        await super(ShellStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel()
        load_modules(self.kernel, module_set(shell_support.MODULE),
                     {shell_support.MODULE: {'critical': True}, DOCUMENTS: {'critical': True}})
        self.room_id, self.root = self.room(self.kernel)
        self.module = importlib.import_module(f'modules.{shell_support.MODULE}.main')
        self.module_state = importlib.import_module(f'modules.{shell_support.MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def test_qrencode_writes_and_zbarimg_reads_back(self):
        names = set(self.module_state.COMMANDS)
        self.assertTrue({'qrencode', 'zbarimg'} <= names, names)
        self.assertEqual(self.notifications(self.kernel, 'safe_shell.command_load_failed'), ())
        work = self.work
        text = self.text_of(await self.call(f'qrencode -o {work}/code.png "https://example.com/doc" && '
                                            f'zbarimg -q {work}/code.png', 'qrencode, zbarimg', paths=f'{work} rw'))
        self.assertIn('[exit code: 0]', text, text)
        self.assertIn('QR-Code:https://example.com/doc', text, text)
        self.assertEqual(self.read('code.png')[:8], b'\x89PNG\r\n\x1a\n')

    async def test_pdf_text_commands_preserve_source_ranges(self):
        self.put('input.pdf', _positioned_pdf())
        path = f'{self.work}/input.pdf'
        result = await self.call(f'pdfinfo "{path}"', 'pdfinfo', paths=f'{self.work} r')
        self.assertIn('Pages:           3', self.text_of(result))
        result = await self.call(f'pdftotext -f 3 -l 3 "{path}" - | grep Third',
                                 'pdftotext, grep', paths=f'{self.work} r')
        self.assertIn('Third page', self.text_of(result))
        output = f'{self.work}/output.md'
        result = await self.call(f'markitdown "{path}" -o "{output}"', 'markitdown', paths=f'{self.work} rw')
        self.assertIn('[exit code: 0]', self.text_of(result))
        self.assertIn('CONTRACT IS ACTIVE', self.read('output.md').decode())

    async def test_pdf_layout_retains_physical_columns(self):
        self.put('columns.pdf', _two_columns_pdf())
        path = f'{self.work}/columns.pdf'
        output = f'{self.work}/columns.txt'
        result = await self.call(f'pdftotext -layout "{path}" "{output}"',
                                 'pdftotext', paths=f'{self.work} rw')
        self.assertIn('[exit code: 0]', self.text_of(result))
        layout = self.read('columns.txt').decode()
        self.assertRegex(layout, r'Left first {5,}Right first\nLeft second {5,}Right second')


    async def test_pdf_drawing_commands_select_and_encode_one_page(self):
        self.put('input.pdf', _positioned_pdf())
        work = self.work
        line = (f'pdftoppm -png -r 30 -f 3 -l 3 "{work}/input.pdf" "{work}/page" && '
                f'pdftocairo -svg --text-to-path -f 3 -l 3 "{work}/input.pdf" "{work}/page.svg"')
        result = await self.call(line, 'pdftoppm, pdftocairo', paths=f'{work} rw')
        self.assertIn('[exit code: 0]', self.text_of(result))
        self.assertEqual(self.read('page-3.png')[:8], b'\x89PNG\r\n\x1a\n')
        self.assertIn(b'<svg', self.read('page.svg'))

    async def test_pdfimages_decodes_embedded_samples_on_selected_pages(self):
        from modules.documents import engine

        pixel = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAIAAAUAAQyuF2kAAAAASUVORK5CYII=')
        pictured = engine.create('<img src="pixel.png"/>', to='pdf', markup='html', images={'pixel.png': pixel})
        plain = engine.create('Plain page', to='pdf')
        merged = engine.libs()[3].merge_pdf([(plain, None), (pictured, None)])
        self.put('input.pdf', merged)
        work = self.work
        result = await self.call(f'pdfimages -png -f 2 -l 2 "{work}/input.pdf" "{work}/image"',
                                 'pdfimages', paths=f'{work} rw')
        self.assertIn('[exit code: 0]', self.text_of(result))
        self.assertEqual(self.read('image-000.png')[:8], b'\x89PNG\r\n\x1a\n')

    async def test_shell_office_and_pdf_conversion_round_trip(self):
        self.put('Исходный файл.md', '# Отчёт\n\nДанные контрольной проверки.'.encode())
        work = self.work
        line = (f'pandoc "{work}/Исходный файл.md" -o "{work}/Проверка.docx" && '
                f'soffice --headless --convert-to pdf --outdir "{work}" "{work}/Проверка.docx" && '
                f'qpdf "{work}/Проверка.pdf" --pages . 1 -- "{work}/chosen.pdf" && '
                f'pdfinfo "{work}/chosen.pdf"')
        result = await self.call(line, 'pandoc, soffice, qpdf, pdfinfo', paths=f'{work} rw')
        self.assertIn('[exit code: 0]', self.text_of(result))
        self.assertIn('Pages:           1', self.text_of(result))
        self.assertEqual(self.read('Проверка.docx')[:2], b'PK')
        self.assertEqual(self.read('chosen.pdf')[:5], b'%PDF-')

    async def test_pandoc_logical_word_and_native_excel_html(self):
        from modules.documents import engine
        for ext, markup, expected, absent in (
                ('docx', '<header><p>Running title</p></header><p>Body</p>', 'Body', 'Running title'),
                ('xlsx', '<workbook><sheet name="S"><table><tr><td style="color:#334455">A|B</td>'
                 '</tr></table></sheet></workbook>', '#334455', 'Running title')):
            self.put('source.' + ext, engine.create(markup, to=ext, markup='html'))
            result = await self.call(f'pandoc "{self.work}/source.{ext}" -t html', 'pandoc', paths=f'{self.work} r')
            text = self.text_of(result)
            self.assertIn('[exit code: 0]', text)
            self.assertIn(expected, text)
            self.assertNotIn(absent, text)

    async def test_pandoc_word_profile_and_writer_diagnostics(self):
        work = self.work
        self.put('source.md', b'# Heading\n\nBody.')
        for flags, margin in (('', b'w:left="1134"'), ('--standard gost-7.32', b'w:left="1701"')):
            result = await self.call(f'pandoc "{work}/source.md" {flags} -o "{work}/result.docx"',
                                     'pandoc', paths=f'{work} rw')
            self.assertIn('[exit code: 0]', self.text_of(result))
            with zipfile.ZipFile(io.BytesIO(self.read('result.docx'))) as package:
                self.assertIn(margin, package.read('word/document.xml'))

        self.put('warn.html', b'<presentation><slide><p style="border-bottom:1pt solid red">A</p></slide></presentation>')
        result = await self.call(f'pandoc "{work}/warn.html" -o "{work}/warn.pptx"', 'pandoc', paths=f'{work} rw')
        self.assertIn('[exit code: 0]', self.text_of(result))
        self.assertIn('[IGNORED] pptx <p>', self.text_of(result))
        self.assertTrue(self.read('warn.pptx').startswith(b'PK'))

        result = await self.call(f'pandoc "{work}/source.md" --standard gost-2.105-eskd -o "{work}/eskd.docx"',
                                 'pandoc', paths=f'{work} rw')
        self.assertIn('[exit code: 1]', self.text_of(result))
        self.assertIn('ESKD frame and title block', self.text_of(result))
        self.assertFalse(os.path.exists(os.path.join(work, 'eskd.docx')))

    async def test_pdf_package_commands_use_valid_single_page_documents(self):
        self.put('input.pdf', _positioned_pdf())
        work = self.work
        line = (f'pdfseparate -f 2 -l 3 "{work}/input.pdf" "{work}/part-%d.pdf" && '
                f'pdfunite "{work}/part-3.pdf" "{work}/part-2.pdf" "{work}/result.pdf" && '
                f'pdftotext -f 1 -l 1 "{work}/result.pdf" -')
        result = await self.call(line, 'pdfseparate, pdfunite, pdftotext', paths=f'{work} rw')
        self.assertIn('[exit code: 0]', self.text_of(result))
        self.assertIn('Third page', self.text_of(result))


class _DocumentsFacadeCase(HeavyStandCase):
    extra = ()

    async def asyncSetUp(self):
        await super(HeavyStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel()
        table = {heavy_support.MODULE: {'critical': True}, DOCUMENTS: {'critical': False}}
        table.update({name: {'critical': False} for name in self.extra})
        load_modules(self.kernel, module_set(heavy_support.MODULE, self.extra), table)
        self.room_id, self.root = self.room(self.kernel)
        self.module_state = importlib.import_module(f'modules.{heavy_support.MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def run_script(self, script, packages):
        await self.catalog_ready()
        messages, answer = await self.call(script=script, packages=packages, paths=f'{self.work} rw')
        return self.local_text(messages) + self.text_of(answer)


class FacadeDoorTest(_DocumentsFacadeCase):
    async def test_word_canvas_and_sheet_connectors_survive_edit(self):
        word = self.work + '/canvas.docx'
        excel = self.work + '/drawing.xlsx'
        result = await self.run_script(f"""
from docx import Document
from openpyxl import Workbook, load_workbook
d = Document()
d.add_paragraph("Keep me")
w = Workbook()
w.active["A1"] = "Keep me"
for shapes in [d.add_drawing_canvas(4000000, 3000000), w.active.drawing_shapes]:
    assert len(shapes) == 0
    edge = shapes.add_connector("bentConnector5", 200000, 100000, 2000000, 2200000)
    upper = shapes.add_shape("ellipse", 0, 0, 400000, 400000)
    lower = shapes.add_shape("ellipse", 700000, 900000, 400000, 400000)
    edge.begin_connect(upper, 4)
    edge.end_connect(lower, 0)
    edge.line.head_end = "triangle"
    edge.line.tail_end = "triangle"
    edge.adjustments[2] = -1.25
d.save({word!r})
w.save({excel!r})
d = Document({word!r})
w = load_workbook({excel!r})
for shapes in [d.drawing_canvases[0], w.active.drawing_shapes]:
    assert len(shapes) == 3
    assert shapes[0].preset == "bentConnector5"
    assert shapes[0].line.head_end == "triangle" and shapes[0].line.tail_end == "triangle"
    assert shapes[0].adjustments[2] == -1.25
    shapes[0].adjustments[1] = 0.75
d.save({word!r})
w.save({excel!r})
assert Document({word!r}).drawing_canvases[0][0].adjustments[1] == 0.75
assert load_workbook({excel!r}).active.drawing_shapes[0].adjustments[1] == 0.75
assert Document({word!r}).paragraphs[0].text == "Keep me"
assert load_workbook({excel!r}).active["A1"].value == "Keep me"
print("drawings verified")
""", 'Documents')
        self.assertIn('drawings verified', result, result)

        from modules.documents.lib import microviz
        for path, part in ((word, 'word/document.xml'), (excel, 'xl/drawings/drawing1.xml')):
            with zipfile.ZipFile(path) as package:
                tree = ET.fromstring(package.read(part))
            self.assertEqual(tree.find('.//{*}stCxn').get('idx'), '4')
            self.assertEqual(tree.find('.//{*}endCxn').get('idx'), '0')
            with open(path, 'rb') as stream:
                page = microviz.open(stream.read()).pages[0]
            stack = list(page.scene().items)
            lines = []
            while stack:
                item = stack.pop()
                if (item.meta or {}).get('role') == 'connector':
                    lines.append(item.points)
                stack.extend(getattr(item, 'children', []))
            self.assertEqual(len(lines), 1, path)
            self.assertGreater(len(lines[0]), 2)

        # Excel stores the external sheet anchor separately from the local rotated frame.
        # A sheet with no populated cells still needs a viewport for its drawing paths.
        variant = io.BytesIO()
        with zipfile.ZipFile(excel) as src, zipfile.ZipFile(variant, 'w') as dst:
            for name in src.namelist():
                data = src.read(name)
                if name == 'xl/drawings/drawing1.xml':
                    tree = ET.fromstring(data)
                    xf = tree.find('.//{*}cxnSp/{*}spPr/{*}xfrm')
                    xf.set('rot', '5400000')
                    xf.find('{*}ext').attrib.update(cx='254000', cy='2540000')
                    data = ET.tostring(tree, encoding='utf-8')
                elif name == 'xl/worksheets/sheet1.xml':
                    tree = ET.fromstring(data)
                    tree.find('{*}sheetData').clear()
                    data = ET.tostring(tree, encoding='utf-8')
                dst.writestr(name, data)
        scene = microviz.open(variant.getvalue()).pages[0].scene()
        line = next(it for it in scene.items if (it.meta or {}).get('role') == 'connector')
        self.assertAlmostEqual(abs(line.points[-1][0] - line.points[0][0]), 200)
        self.assertAlmostEqual(abs(line.points[-1][1] - line.points[0][1]), 20)
        self.assertGreaterEqual(scene.width_pt, max(x for x, y in line.points))
        self.assertGreaterEqual(scene.height_pt, max(y for x, y in line.points))

    async def test_line_write_order_reset_and_frame_guard(self):
        path = self.work + '/order.pptx'
        answer = await self.run_script(f"""
from pptx import Presentation
from pptx.enum.shapes import MSO_CONNECTOR
from pptx.dml.color import RGBColor
p = Presentation()
slide = p.slides.add_slide(p.slide_layouts[6])
edge = slide.shapes.add_connector(MSO_CONNECTOR.ELBOW, 0, 0, 2000000, 1500000)
edge.line.tail_end = "triangle"
edge.line.fill.solid()
edge.line.fill.fore_color.rgb = RGBColor(35, 67, 89)
edge.line.width = 12345
edge.line.width = None
frame = slide.shapes.add_table(2, 2, 0, 0, 1000000, 1000000)
try:
    frame.line.width = 25400
except Exception as error:
    print(error)
p.save({path!r})
print("saved")
""", 'Documents')
        self.assertIn('saved', answer, answer)
        with zipfile.ZipFile(path) as package:
            root = ET.fromstring(package.read('ppt/slides/slide1.xml'))
        ln = root.find('.//{*}cxnSp/{*}spPr/{*}ln')
        with self.subTest('order'):
            self.assertEqual([el.tag.split('}')[-1] for el in ln], ['solidFill', 'tailEnd'])
        with self.subTest('reset'):
            self.assertNotIn('w', ln.attrib)
        with self.subTest('owner'):
            self.assertIsNone(root.find('.//{*}graphicFrame/{*}spPr'))
            self.assertIn('graphicFrame', answer)

    async def test_line_live_tree_and_picture(self):
        self.put('circle.svg', b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10">'
                 b'<circle cx="5" cy="5" r="4"/></svg>')
        source = self.work + '/circle.svg'
        output = self.work + '/outline.pptx'
        answer = await self.run_script(f"""
from pptx import Presentation
from pptx.enum.dml import MSO_THEME_COLOR
from pptx.oxml.xmlchemy import OxmlElement
p = Presentation()
slide = p.slides.add_slide(p.slide_layouts[6])
pic = slide.shapes.add_picture({source!r}, 0, 0, width=914400)
props = pic.element.find("p:spPr")
line = pic.line
assert line.compound is None
line.reset('dash')
try:
    line.width = -1
except Exception as error:
    print(error)
assert props.find('a:ln') is None
line.width = 0
ln = props.find('a:ln')
assert ln.get('w') == '0'
ln.set('cap', 'sq')
assert line.cap == 'sq'
line.cap = 'rnd'
assert ln.get('cap') == 'rnd'
line.color.rgb = '123456'
alpha = OxmlElement('a:alpha')
alpha.set('val', '75000')
ln.find('a:solidFill').find('a:srgbClr').append(alpha)
line.fill.fore_color.theme_color = MSO_THEME_COLOR.ACCENT_2
assert ln.find('a:solidFill').find('a:schemeClr').find('a:alpha').get('val') == '75000'
line.width = 25400
p.save({output!r})
p.close()
try:
    line.width = 12700
except Exception as error:
    print("closed", error)
print("saved")
""", 'Documents')
        self.assertIn('saved', answer, answer)
        self.assertIn('closed', answer)
        self.assertIn('EMU', answer)
        with zipfile.ZipFile(output) as package:
            root = ET.fromstring(package.read('ppt/slides/slide1.xml'))
        ln = root.find('.//{*}pic/{*}spPr/{*}ln')
        self.assertEqual(ln.attrib, {'w': '25400', 'cap': 'rnd'})
        self.assertEqual(ln[0][0][0].get('val'), '75000')

    async def test_office_line_properties_and_resets(self):
        from modules.documents.lib import microviz
        paths = [os.path.join(self.work, 'lines.' + ext) for ext in ('docx', 'xlsx', 'pptx')]
        answer = await self.run_script(f"""
from docx import Document
from openpyxl import Workbook, load_workbook
from pptx import Presentation
from pptx.util import Pt
from pptx.enum.shapes import MSO_CONNECTOR
from pptx.enum.dml import MSO_LINE, MSO_LINE_DASH_STYLE
word, sheet, deck = {paths!r}
doc = Document()
book = Workbook()
prs = Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[6])
edges = [slide.shapes.add_connector(MSO_CONNECTOR.ELBOW, 0, 0, 2000000, 1500000)]
for shapes in [doc.add_drawing_canvas(4000000,3000000), book.active.drawing_shapes]:
    edges.append(shapes.add_connector('bentConnector3', 0, 0, 2000000, 1500000))
for edge in edges:
    line = edge.line
    line.compound = 'dbl'
    line.width = Pt(4)
    line.tail_end = 'stealth'
    line.tail_width = 'lg'
    line.head_length = 'sm'
    line.head_end = 'diamond'
    line.miter_limit = 6
    line.cap = 'rnd'
    line.dash_style = MSO_LINE.DASH
    line.color.rgb = '1B4265'
    assert line.dash_style == MSO_LINE_DASH_STYLE.DASH
    line.custom_dash = [(2, 1), (1, 1)]
    assert line.dash_style is None
doc.save(word)
book.save(sheet)
prs.save(deck)
doc = Document(word)
book = load_workbook(sheet)
prs = Presentation(deck)
for edge in [doc.drawing_canvases[0][0], book.active.drawing_shapes[0], prs.slides[0].shapes[0]]:
    line = edge.line
    assert line.compound == 'dbl' and line.width.pt == 4 and line.cap == 'rnd'
    assert line.join == 'miter' and line.miter_limit == 6
    assert line.head_end == 'diamond' and line.head_length == 'sm'
    assert line.tail_end == 'stealth' and line.tail_width == 'lg'
    assert line.custom_dash == [(2, 1), (1, 1)]
    try:
        line.custom_dash = [(2, 1), (-1, 0)]
    except Exception as error:
        print(error)
    assert line.custom_dash == [(2, 1), (1, 1)]
    line.dash_style = 'solid'
    assert line.custom_dash is None and line.dash_style == MSO_LINE.SOLID
    line.reset('dash')
    assert line.dash_style is None
    line.join = 'bevel'
    assert line.miter_limit is None
    line.reset('head')
    assert line.head_end == 'none' and line.head_length is None
doc.save(word)
book.save(sheet)
prs.save(deck)
print('lines verified')
""", 'Documents')
        self.assertIn('lines verified', answer, answer)
        self.assertEqual(answer.count('custom_dash requires'), 3, answer)
        for path, part in zip(paths, ('word/document.xml', 'xl/drawings/drawing1.xml',
                                      'ppt/slides/slide1.xml')):
            with self.subTest(part=part):
                with zipfile.ZipFile(path) as package:
                    root = ET.fromstring(package.read(part))
                line = root.find('.//{*}spPr/{*}ln')
                self.assertEqual(line.attrib, {'cmpd': 'dbl', 'w': '50800', 'cap': 'rnd'})
                self.assertEqual([el.tag.split('}')[-1] for el in line], ['solidFill', 'bevel', 'tailEnd'])
                self.assertEqual(line[-1].attrib, {'type': 'stealth', 'w': 'lg'})
                with open(path, 'rb') as source:
                    page = microviz.open(source.read()).pages[0]
                self.assertIn('1B4265', str(page.svg()).upper())
                self.assertTrue(page.render(dpi=96).png().startswith(b'\x89PNG'))

    async def test_connector_adjustment_survives_reopen(self):
        target = self.work + '/connector.pptx'
        result = await self.run_script(f"""
from pptx import Presentation
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.util import Pt
p = Presentation()
slide = p.slides.add_slide(p.slide_layouts[6])
c = slide.shapes.add_connector(MSO_CONNECTOR.ELBOW, Pt(200), Pt(10), Pt(30), Pt(110))
upper = slide.shapes.add_shape(MSO_SHAPE.OVAL, Pt(180), Pt(10), Pt(40), Pt(40))
lower = slide.shapes.add_shape(MSO_SHAPE.OVAL, Pt(10), Pt(150), Pt(40), Pt(40))
c.begin_connect(upper, 4)
c.end_connect(lower, 0)
assert len(c.adjustments) == 1
assert c.adjustments[0] == 0.5
c.adjustments[0] = -0.25
p.save({target!r})
c = Presentation({target!r}).slides[0].shapes[0]
assert c.adjustments[0] == -0.25
multi = slide.shapes.add_connector(MSO_CONNECTOR.CURVE, 0, 0, 1000000, 2000000, preset="curvedConnector5")
assert len(multi.adjustments) == 3
multi.adjustments[1] = -1.25
multi.adjustments[2] = 1.75
multi.adjustments.reset(1)
assert multi.adjustments[1] == 0.5 and multi.adjustments[2] == 1.75
c.adjustments.reset(0)
assert c.adjustments[0] == 0.5
print("connector verified")
""", 'Documents')
        self.assertIn('connector verified', result, result)
        with zipfile.ZipFile(target) as package:
            root = ET.fromstring(package.read('ppt/slides/slide1.xml'))
        shape = root.find('.//{*}cxnSp')
        self.assertEqual(shape.find('.//{*}stCxn').attrib, {'id': '3', 'idx': '4'})
        self.assertEqual(shape.find('.//{*}endCxn').attrib, {'id': '4', 'idx': '0'})
        self.assertEqual(shape.find('.//{*}xfrm').get('flipH'), '1')
        self.assertEqual(shape.find('.//{*}gd').get('fmla'), 'val -25000')

    async def test_merge_keeps_page_order_and_bookmark_targets_after_failed_insert(self):
        from tests.stand.documents.test_tools import _pdf_objects
        from modules.documents.lib import micropdf
        data = _pdf_objects([
            b"<< /Type /Catalog /Pages 2 0 R /Outlines 5 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 101 200] >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 202 200] >>",
            b"<< /Type /Outlines /First 6 0 R /Last 6 0 R /Count 1 >>",
            b"<< /Title (Second) /Parent 5 0 R /Dest [4 0 R /Fit] >>"])
        self.put('parts.pdf', data)
        source = self.work + '/parts.pdf'
        target = self.work + '/joined.pdf'
        result = await self.run_script(f"""
from PyPDF2 import PdfMerger, PdfReader
r = PdfReader({source!r})
m = PdfMerger()
m.append(r, outline_item="Раздел")
try:
    m.merge(1, r, pages=[0, 7])
except Exception as error:
    print(error)
m.merge(1, r, pages=[1], import_outline=False)
m.write({target!r})
print([int(p.mediabox.width) for p in PdfReader({target!r}).pages])
""", 'Documents')
        self.assertIn('invalid page index', result)
        self.assertIn('[101, 202, 202]', result)
        src = micropdf._MergeSource(self.read('joined.pdf'), None, micropdf._organism(None))
        try:
            doc = src.doc
            root = doc.resolve(doc.catalog()['Outlines'])
            parent = doc.resolve(root['First'])
            child = doc.resolve(parent['First'])
            self.assertEqual(root['Count'], 2)
            self.assertEqual(parent['Title'].decode('utf-16'), 'Раздел')
            self.assertEqual(child['Title'], b'Second')
            self.assertEqual(parent['Dest'][0].num, src.pages[0][0].num)
            self.assertEqual(child['Dest'][0].num, src.pages[2][0].num)
        finally:
            src.close()

    async def test_markdown_text_format_hint_for_path_and_open_file(self):
        self.put('export.bin', b'Name\tCount\nPages\t3\n')
        path = self.work + '/export.bin'
        result = await self.run_script(f"""
from markitdown import MarkItDown
converter = MarkItDown()
by_path = converter.convert_local({path!r}, file_extension=".tsv").text_content
with open({path!r}, "rb") as stream:
    assert converter.convert(stream, file_extension=".tsv").text_content == by_path
assert "| Pages | 3 |" in by_path
try:
    converter.convert_local({path!r}, unrecognized=True)
except Exception as error:
    print(error)
print("checked table")
""", 'Documents')
        self.assertIn('unsupported conversion options: unrecognized', result)
        self.assertIn('checked table', result)

    async def test_pdf_page_images_named_nested_inline_and_blank(self):
        from tests.stand.documents.test_tools import _pdf_objects
        stream = b"q /Used Do /Used Do Q BI /W 1 /H 1 /BPC 8 /CS /RGB ID xyz EI"
        data = _pdf_objects([
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 /MediaBox [0 0 100 100] "
            b"/Resources << /XObject << /Used 5 0 R /Form 6 0 R >> >> >>",
            b"<< /Type /Page /Parent 2 0 R /Contents 7 0 R >>",
            b"<< /Type /Page /Parent 2 0 R /Resources << >> >>",
            b"<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /BitsPerComponent 8 "
            b"/ColorSpace /DeviceRGB /Length 3 >>\nstream\nabc\nendstream",
            b"<< /Type /XObject /Subtype /Form /BBox [0 0 1 1] /Length 0 "
            b"/Resources << /XObject << /Unused 5 0 R /Cycle 6 0 R >> >> >>\nstream\n\nendstream",
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream)])
        self.put('images.pdf', data)
        path = self.work + '/images.pdf'
        result = await self.run_script(f"""
from pypdf import PdfReader
reader = PdfReader({path!r})
pages = reader.pages
images = pages[0].images
assert images.keys() == ["/Used", ["/Form", "/Unused"], "~0~"]
assert len(images) == 3 and len(pages[1].images) == 0
assert images[0].name == "Used.png" and images[-1].name == "~0~.png"
assert images["/Used"].data == images[["/Form", "/Unused"]].data
for image in images:
    assert image.data[1:4] == b"PNG"
reader.close()
for i in range(2):
    try:
        if i == 0:
            image.data
        else:
            images.keys()
    except Exception as error:
        print("closed resource", str(error))
print("all page images verified")
""", 'Documents')
        self.assertIn('all page images verified', result)
        self.assertEqual(result.count("closed resource"), 2, result)

    async def test_replacing_shared_sheet_link_retains_other_cells_destination(self):
        path = self.work + '/shared.xlsx'
        table = ('<workbook><sheet name="Sources"><table><tr>'
                 '<td><a href="https://example.org/shared">First</a></td>'
                 '<td><a href="https://example.org/shared">Second</a></td>'
                 '</tr></table></sheet></workbook>')
        result = await self.run_script(f"""
from openpyxl import load_workbook
doctools.create({path!r}, html={table!r})
book = load_workbook({path!r})
a = book.active["A1"]
b = book.active["B1"]
assert a.hyperlink.id == b.hyperlink.id
a.hyperlink.target = "https://example.org/new"
assert a.hyperlink.id != b.hyperlink.id
book.save({path!r})
sheet = load_workbook({path!r}).active
assert sheet["A1"].hyperlink.target == "https://example.org/new"
assert sheet["B1"].hyperlink.target == "https://example.org/shared"
print("verified")
""", 'Documents')
        self.assertIn('verified', result)

    async def test_explicit_unsupported_modes_report_the_argument(self):
        for setting in ('read_only=True', 'keep_links=False', 'keep_vba=True', 'rich_text=True'):
            result = await self.run_script(f'openpyxl.load_workbook("unused.xlsx", {setting})', 'Documents')
            self.assertIn('does not implement ' + setting, result)
        result = await self.run_script('page = pypdf.PdfWriter().add_blank_page(10, 10)\n'
                                       'page.extract_text(orientations=[0])', 'Documents')
        self.assertIn('does not implement these options: orientations', result)

    async def test_merge_word_blocks_and_invalidate_detached_runs(self):
        pixel = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAIAAAUAAQyuF2kAAAAASUVORK5CYII=')
        self.put('pixel.png', pixel)
        result = await self.run_script(f"""
from docx import Document
from docx.oxml import OxmlElement
d=Document()
t=d.add_table(2,2)
a=t.cell(0,0)
a.text='Before'
r=a.paragraphs[0].runs[0]
font=r.font
a.text='Start'
for i in [0,1]:
    try:
        if i==0:
            r.text='Lost'
        else:
            font.bold=True
    except Exception as e:
        print('expired',e)
b=t.cell(0,1)
b.add_table(1,1).cell(0,0).text='Nested'
t.cell(1,0).paragraphs[0].add_run().add_picture({self.work+'/pixel.png'!r})
moved=t.cell(1,1).paragraphs[0].add_run('End')
merged=t.cell(1,1).merge(a)
moved.bold=True
assert len(merged.tables)==1
assert merged.tables[0].cell(0,0).text=='Nested'
assert t.cell(1,1).text==merged.text
h=d.sections[0].header.add_table(1,2,5000000)
p=h.cell(0,1).paragraphs[0]
p.element.append(OxmlElement('w:fldSimple'))
p.add_run('Field').italic=True
p.add_hyperlink('HeaderLink','https://example.org/h')
h.cell(0,0).merge(h.cell(0,1))
d.save({self.work+'/merged.docx'!r})
reopened=Document({self.work+'/merged.docx'!r})
assert reopened.tables[0].cell(0,0).tables[0].cell(0,0).text=='Nested'
print('done')
""", 'Documents')
        self.assertIn('done',result,result)
        self.assertEqual(result.count('expired'),2,result)
        with zipfile.ZipFile(self.work+'/merged.docx') as pkg:
            xml = ET.fromstring(pkg.read('word/document.xml'))
            self.assertEqual(len(xml.findall('.//{*}tbl')),2)
            self.assertEqual(len(xml.findall('.//{*}drawing')),1)
            self.assertEqual([x.text for x in xml.findall('.//{*}t')],['Start','Nested','End'])
            self.assertEqual([pkg.read(k) for k in pkg.namelist() if k.startswith('word/media/')],[pixel])
            header = ET.fromstring(pkg.read(next(k for k in pkg.namelist() if k.startswith('word/header'))))
            self.assertIsNotNone(header.find('.//{*}fldSimple'))
            self.assertIsNotNone(header.find('.//{*}i'))
            self.assertEqual(header.find('.//{*}hyperlink//{*}t').text,'HeaderLink')
            rels=ET.fromstring(pkg.read(next(k for k in pkg.namelist() if k.startswith('word/_rels/header'))))
            self.assertIn('https://example.org/h',[n.get('Target') for n in rels])
            rels=ET.fromstring(pkg.read('word/_rels/document.xml.rels'))
            image_id=next(iter(xml.find('.//{*}blip').attrib.values()))
            target=next(n.get('Target') for n in rels if n.get('Id')==image_id)
            self.assertEqual(pkg.read('word/'+target),pixel)

    async def test_old_text_properties_after_clear_and_close(self):
        result = await self.run_script(f"""
from docx import Document
from pptx import Presentation
d=Document()
p=d.add_paragraph('first')
font=p.runs[0].font
p.text='new'
old=p.runs[0]
p.clear()
current=p.add_run('kept')
deck=Presentation()
slide=deck.slides.add_slide(deck.slide_layouts[6])
frame=slide.shapes.add_textbox(0,0,5000000,2000000).text_frame
frame.text='before'
rp=frame.paragraphs[0]
rf=rp.runs[0].font
rp.clear()
rp.text='kept'
extra=frame.add_paragraph()
extra.text='gone'
frame.clear()
rp.text='visible'
for i in range(4):
    try:
        if i==0:
            font.italic=True
        elif i==1:
            old.text='lost'
        elif i==2:
            rf.bold=True
        else:
            extra.text='lost'
    except Exception as e:
        print('expired',i,e)
assert current.text=='kept' and rp.text=='visible'
d.save({self.work+'/live.docx'!r})
deck.save({self.work+'/live.pptx'!r})
d.close()
deck.close()
for i in range(2):
    try:
        if i==0:
            current.text='lost'
        else:
            rp.text='lost'
    except Exception as e:
        print('expired',i,e)
assert Document({self.work+'/live.docx'!r}).paragraphs[0].text=='kept'
assert Presentation({self.work+'/live.pptx'!r}).slides[0].shapes[0].text=='visible'
print('verified')
""", 'Documents')
        self.assertIn('verified', result, result)
        self.assertEqual(result.count('expired'), 6, result)

    async def test_merge_slide_geometry_split_and_content(self):
        from modules.documents.lib import microviz
        path = self.work+'/slide.pptx'
        result = await self.run_script(f"""
from pptx import Presentation
p=Presentation()
s=p.slides.add_slide(p.slide_layouts[6])
t=s.shapes.add_table(2,3,200000,200000,8400000,2600000).table
for i in range(2):
    for j in range(2):
        t.cell(i,j).text=f'Part{{i}}{{j}}'
last=t.cell(1,1).text_frame.paragraphs[0].runs[0]
last.font.bold=True
last.hyperlink.address='https://example.org/p'
t.cell(1,1).merge(t.cell(0,0))
try:
    t.cell(0,1).merge(t.cell(0,2))
except Exception as e:
    print('overlap',e)
t.last_col=True
p.save({path!r})
q=Presentation({path!r})
t=q.slides[0].shapes[0].table
assert t.last_col
assert len([c for c in t.iter_cells() if c.is_merge_origin])==1
assert len([c for c in t.iter_cells() if c.is_spanned])==3
assert t.cell(1,0).span_width==2 and t.cell(0,1).span_height==2
assert t.cell(1,1).text==''
a=t.cell(0,0)
assert a.text=='Part00\\nPart01\\nPart10\\nPart11'
a.split()
assert len([c for c in t.iter_cells() if c.is_spanned or c.is_merge_origin])==0
assert a.text.endswith('Part11')
t.cell(0,2).element.set('gridSpan','1')
t.cell(0,2).element.set('vMerge','0')
assert not t.cell(0,2).is_merge_origin and not t.cell(0,2).is_spanned
q.save({self.work+'/split.pptx'!r})
table=Presentation({self.work+'/split.pptx'!r}).slides[0].shapes[0].table
assert len([c for c in table.iter_cells() if c.is_spanned or c.is_merge_origin])==0
assert table.cell(0,0).text==a.text
print('done')
""", 'Documents')
        self.assertIn('done',result,result)
        self.assertIn('overlap',result)
        for name in ('slide.pptx','split.pptx'):
            with zipfile.ZipFile(self.work+'/'+name) as pkg:
                xml=ET.fromstring(pkg.read('ppt/slides/slide1.xml'))
                self.assertEqual(len(xml.findall('.//{*}hlinkClick')),1)
                self.assertEqual([x.text for x in xml.findall('.//{*}t') if x.text],
                                 ['Part00','Part01','Part10','Part11'])
                rels=ET.fromstring(pkg.read('ppt/slides/_rels/slide1.xml.rels'))
                self.assertEqual([n.get('Target') for n in rels if n.get('Type').endswith('/hyperlink')],
                                 ['https://example.org/p'])
        page = microviz.open(self.read('slide.pptx')).pages[0]
        svg = str(page.svg(glyphs="text"))
        for part in ('Part00','Part01','Part10','Part11'):
            self.assertEqual(svg.count(part),1,svg[:650])
        self.assertTrue(page.render(dpi=96).png().startswith(b'\x89PNG'))

    async def test_merged_sheet_rejects_all_value_writes(self):
        from modules.documents.lib import microooxml
        path = self.work+'/merged.xlsx'
        result = await self.run_script(f"""
from openpyxl import Workbook,load_workbook
w=Workbook()
s=w.active
s.append(['A','B','C'])
b=s['B1']
from openpyxl.styles import Border, Side, Font
b.border=Border(right=Side(style='double',color='123456'))
b.font=Font(italic=True)
s.merge_cells('A1:B1')
s.merge_cells('A1:B1')
assert b.value is None
for i in range(4):
    try:
        if i==0:
            s['B1']=12
        elif i==1:
            b.set_text('forbidden')
        elif i==2:
            b.value='=SUM(A1)'
        else:
            s.merge_cells('B1:C1')
    except Exception as e:
        print('blocked',i,e)
w.save({path!r})
saved=load_workbook({path!r}).active
assert saved['B1'].value is None and saved['C1'].value=='C'
assert saved['B1'].font.italic and saved['B1'].border.right.style=='double'
s.unmerge_cells('A1:B1')
assert b.font.italic and b.border.right.style=='double'
b.value=9
assert s['B1'].value==9
s.merge_cells('A1:B1')
from openpyxl.xml.functions import Element
value=Element('x:v')
value.text='25'
b.element.append(value)
try:
    w.save({self.work+'/bad.xlsx'!r})
except Exception as e:
    print('blocked',4,e)
print('done')
""",'Documents')
        self.assertIn('done',result,result)
        self.assertEqual(result.count('blocked'),5,result)
        self.assertFalse(os.path.exists(self.work+'/bad.xlsx'))
        edit=microooxml.open(self.read('merged.xlsx')).edit
        with self.assertRaisesRegex(microooxml.UnsupportedError,'merged'):
            edit.set_cell('Sheet','B1','hidden')
        self.assertIsNone(edit.get_cell('Sheet','B1'))

    async def test_pdf_page_collection_keeps_writer_order(self):
        path = self.work+'/live.pdf'
        result = await self.run_script(f"""
from pypdf import PdfReader,PdfWriter
w=PdfWriter()
pages=w.pages
for i in range(5):
    w.add_blank_page(100+i,200)
assert len(pages)==5
old=pages[1]
saved=pages[::-2]
assert [int(p.mediabox.width) for p in saved]==[104,102,100]
del pages[4:1:-2]
assert len(pages)==3
del pages[:0]
del pages[0]
assert old.page_number==0
old.rotate(90)
w.write({path!r})
r=PdfReader({path!r})
assert [int(p.mediabox.width) for p in r.pages]==[101,103]
reference=PdfWriter()
for width in [100,101,103]:
    reference.add_blank_page(width,200)
reference.remove_page(0)
reference.pages[0].rotate(90)
reference.write({self.work+'/reference.pdf'!r})
other=PdfReader({self.work+'/reference.pdf'!r})
assert [(p.mediabox.width,p.rotation) for p in r.pages]==[(p.mediabox.width,p.rotation) for p in other.pages]
assert r.pages[0].rotation==90
for i in range(5):
    try:
        if i==0:
            del r.pages[0]
        elif i==1:
            del pages[::0]
        elif i==2:
            del pages[4]
        elif i==3:
            del pages['first']
        else:
            w.encrypt('secret')
    except Exception as e:
        print('blocked',i,e)
assert len(pages)==2 and len(r.pages)==2
v=PdfWriter()
v.append(r,pages=[0,0])
v.pages[1].rotate(90)
v.remove_page(0)
v.write({self.work+'/copy.pdf'!r})
assert PdfReader({self.work+'/copy.pdf'!r}).pages[-1].rotation==180
del v.pages[:]
try:
    v.write({path!r})
except Exception as e:
    print('empty',e)
print('done')
""",'Documents')
        self.assertIn('done',result,result)
        self.assertEqual(result.count('blocked'),5,result)
        self.assertIn('empty',result)

    async def test_markdown_transports_table_text_and_html_links(self):
        self.put('csv.bin', '\ufeffItem,Value\r\nOne,a|b\r\nTwo,"line1\r\nline2"\r\nThree,"*lit* \\x <br> `code`"\r\nFour,'.encode())
        self.put('tsv.bin', b'Item\tValue\nOne\ta|b\nTwo\t"line1\nline2"')
        self.put('bad.csv',b'\xff\xfa')
        self.put('links.html',b'<p>Before <a href="https://example.org/a">Alpha</a></p><table><tr><th>Title</th></tr><tr><td><a href="https://example.org/b">Beta</a></td></tr></table><p>After</p><script>hidden</script>')
        result = await self.run_script(f"""
from markitdown import MarkItDown
from docx import Document
m=MarkItDown()
with open({self.work+'/csv.bin'!r},'rb') as src:
    md=m.convert(src,file_extension='.csv').markdown
print(md)
assert md==m.convert({self.work+'/csv.bin'!r},file_extension='csv').text_content
short=m.convert_local({self.work+'/tsv.bin'!r},file_extension='.tsv').text_content
assert md.startswith(short)
try:
    m.convert_local({self.work+'/tsv.bin'!r},invalid_option=True)
except Exception as e:
    print('options',e)
doctools.create({self.work+'/table.docx'!r},markdown=md)
t=Document({self.work+'/table.docx'!r}).tables[0]
assert len(t.rows)==5 and len(t.columns)==2
for i in range(5):
    print(i,t.cell(i,1).text)
assert t.cell(1,1).text=='a|b'
assert t.cell(2,1).text=='line1\\nline2'
assert t.cell(3,1).text=='*lit* \\\\x <br> `code`'
assert t.cell(4,1).text==''
try:
    m.convert({self.work+'/bad.csv'!r})
except Exception as e:
    print('encoding',e)
html=m.convert({self.work+'/links.html'!r}).markdown
print(html)
assert 'hidden' not in html
doctools.create({self.work+'/links.docx'!r},markdown=html)
print('done')
""",'Documents')
        self.assertIn('done',result,result)
        self.assertIn('encoding',result)
        self.assertIn('invalid_option',result)
        from modules.documents import engine
        direct=engine.create(self.read('links.html').decode().split('<script>')[0],to='docx',markup='html')
        for data in (direct,self.read('links.docx')):
            text=engine.read(data)['text']
            self.assertIn('[Alpha](https://example.org/a)',text)
            self.assertIn('[Beta](https://example.org/b)',text)
        with zipfile.ZipFile(self.work+'/links.docx') as doc:
            rels=ET.fromstring(doc.read('word/_rels/document.xml.rels'))
            self.assertEqual(sorted(e.get('Target') for e in rels if e.get('Type').endswith('/hyperlink')),
                             ['https://example.org/a','https://example.org/b'])
            self.assertEqual(len(ET.fromstring(doc.read('word/document.xml')).findall('.//{*}tbl')),1)

    async def test_saved_merge_geometry_against_independent_grids(self):
        # Four independently specified results, including the opposite diagonal.
        # Word discards covered columns, PPT keeps a physical grid, Excel stores a range.
        result = await self.run_script(f"""
from docx import Document
from pptx import Presentation
from openpyxl import Workbook, load_workbook
d=Document()
p=Presentation()
w=Workbook()
for i,r,c,y,x,ref in [(0,0,1,0,0,'B1:A1'),(1,1,0,0,0,'A2:A1'),(2,0,0,1,1,'A1:B2'),(3,1,0,0,1,'A2:B1')]:
    word=d.add_table(2,2)
    slide=p.slides.add_slide(p.slide_layouts[6])
    table=slide.shapes.add_table(2,2,0,0,5000000,2000000).table
    sheet=w.active if i==0 else w.create_sheet()
    for a,b,n in [(0,0,1),(0,1,2),(1,0,3),(1,1,4)]:
        word.cell(a,b).text=str(n)
        table.cell(a,b).text=str(n)
        sheet.cell(a+1,b+1,n)
    word.cell(r,c).merge(word.cell(y,x))
    word.cell(r,c).merge(word.cell(y,x))
    table.cell(r,c).merge(table.cell(y,x))
    try:
        table.cell(r,c).merge(table.cell(y,x))
    except Exception as error:
        print("repeat rejected",error)
    sheet.merge_cells(ref)
    sheet.merge_cells(ref)
d.save({self.work+'/grid.docx'!r})
p.save({self.work+'/grid.pptx'!r})
w.save({self.work+'/grid.xlsx'!r})
d=Document({self.work+'/grid.docx'!r})
p=Presentation({self.work+'/grid.pptx'!r})
w=load_workbook({self.work+'/grid.xlsx'!r})
for index in range(4):
    assert d.tables[index].cell(0,0).text==p.slides[index].shapes[0].table.cell(0,0).text
    assert w.worksheets[index]["A1"].value==1
print("read grids")
""", 'Documents')
        self.assertIn('read grids', result, result)
        self.assertEqual(result.count("repeat rejected"), 4, result)
        def attr(element, key, default):
            if element is None:
                return default
            return next((v for k,v in element.attrib.items() if k.split('}')[-1] == key), default)

        def word_cell(cell):
            props = cell.find('./{*}tcPr')
            span = attr(props.find('./{*}gridSpan'), 'val', '1')
            merge = props.find('./{*}vMerge')
            flag = '-' if merge is None else attr(merge, 'val', 'continue')
            return span, flag, ''.join(n.text or '' for n in cell.findall('.//{*}t'))

        def slide_cell(cell):
            return tuple(cell.get(k, v) for k,v in
                         [('gridSpan','1'),('rowSpan','1'),('hMerge','0'),('vMerge','0')]) + (
                             ''.join(n.text or '' for n in cell.findall('.//{*}t')),)

        full = ([[('2','restart','1234')],[('2','continue','')]],
                [[('2','2','0','0','1234'),('1','2','1','0','')],
                 [('2','1','0','1',''),('1','1','1','1','')]], 'A1:B2', {'A1':'1'})
        expected = [
            ([[('2','-','12')],[('1','-','3'),('1','-','4')]],
             [[('2','1','0','0','12'),('1','1','1','0','')],
              [('1','1','0','0','3'),('1','1','0','0','4')]], 'A1:B1', {'A1':'1','A2':'3','B2':'4'}),
            ([[('1','restart','13'),('1','-','2')],[('1','continue',''),('1','-','4')]],
             [[('1','2','0','0','13'),('1','1','0','0','2')],
              [('1','1','0','1',''),('1','1','0','0','4')]], 'A1:A2', {'A1':'1','B1':'2','B2':'4'}),
            full, full]
        with zipfile.ZipFile(self.work+'/grid.docx') as doc, zipfile.ZipFile(self.work+'/grid.pptx') as ppt, \
                zipfile.ZipFile(self.work+'/grid.xlsx') as book:
            tables = ET.fromstring(doc.read('word/document.xml')).findall('.//{*}tbl')
            self.assertEqual(len(tables), 4)
            for i, (word, slide, area, values) in enumerate(expected, 1):
                with self.subTest(case=i):
                    self.assertEqual([[word_cell(c) for c in r.findall('./{*}tc')]
                                      for r in tables[i-1].findall('./{*}tr')], word)
                    xml = ET.fromstring(ppt.read(f'ppt/slides/slide{i}.xml'))
                    self.assertEqual([[slide_cell(c) for c in r.findall('./{*}tc')]
                                      for r in xml.findall('.//{*}tr')], slide)
                    xml = ET.fromstring(book.read(f'xl/worksheets/sheet{i}.xml'))
                    self.assertEqual([n.get('ref') for n in xml.findall('.//{*}mergeCell')], [area])
                    self.assertEqual({c.get('r'):c.find('./{*}v').text for c in xml.findall('.//{*}c')
                                      if c.find('./{*}v') is not None}, values)

    async def test_merge_owners_rectangles_and_refused_final_cell(self):
        result = await self.run_script(f"""
from docx import Document
from docx.oxml import OxmlElement
from pptx import Presentation
from openpyxl import Workbook
d=Document()
p=Presentation()
slide=p.slides.add_slide(p.slide_layouts[6])
w=Workbook()
for rows,cols,end in [(1,1,'A1'),(1,2,'B1'),(2,1,'A2'),(2,2,'B2')]:
    word=d.add_table(rows,cols)
    table=slide.shapes.add_table(rows,cols,0,0,3000000,1500000).table
    sheet=w.create_sheet()
    for i in range(rows):
        for j in range(cols):
            word.cell(i,j).text=str(i*cols+j)
            table.cell(i,j).text=str(i*cols+j)
            sheet.cell(i+1,j+1,i*cols+j)
    z=word.cell(rows-1,cols-1).merge(word.cell(0,0))
    assert len(z.paragraphs)==rows*cols
    assert z.merge(z).text==z.text
    table.cell(rows-1,cols-1).merge(table.cell(0,0))
    a=table.cell(0,0)
    assert a.span_height==rows and a.span_width==cols
    if a.is_merge_origin:
        a.split()
        assert a.span_height==1 and a.span_width==1
    sheet.merge_cells(end+':A1')
    sheet.merge_cells('A1:'+end)
    assert sheet['A1'].value==0
    sheet.unmerge_cells('A1:'+end)
t=d.add_table(2,3)
t.cell(0,0).merge(t.cell(0,1))
t.cell(1,2).text='Keep'
bad=d.add_table(1,2)
bad.cell(0,0).text='Preserved'
bad.cell(0,1).element.append(OxmlElement('w:customXml'))
other=slide.shapes.add_table(1,2,0,0,3000000,1500000).table
for i in range(4):
    try:
        if i==0:
            t.cell(1,1).merge(t.cell(0,2))
        elif i==1:
            t.cell(1,2).merge(bad.cell(0,0))
        elif i==2:
            bad.cell(0,0).merge(bad.cell(0,1))
        else:
            other.cell(0,1).merge(table.cell(0,0))
    except Exception as e:
        print('rejected',i,e)
assert bad.cell(0,0).text=='Preserved'
assert t.cell(1,2).text=='Keep'
d.save({self.work+'/matrix.docx'!r})
p.save({self.work+'/matrix.pptx'!r})
w.save({self.work+'/matrix.xlsx'!r})
print('rectangles ok')
""", 'Documents')
        self.assertIn('rectangles ok', result, result)
        self.assertEqual(result.count('rejected'), 4, result)

    async def test_pdf_removal_does_not_redirect_bookmarks(self):
        from tests.stand.documents.test_tools import _pdf_objects
        from modules.documents.lib import micropdf
        data = _pdf_objects([
            b"<< /Type /Catalog /Pages 2 0 R /Outlines 5 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 101 200] >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 202 200] >>",
            b"<< /Type /Outlines /First 6 0 R /Last 6 0 R /Count 1 >>",
            b"<< /Title (Second) /Parent 5 0 R /Dest [4 0 R /Fit] >>"])
        self.put('parts.pdf', data)
        result = await self.run_script(f"""
from PyPDF2 import PdfWriter, PdfReader
w=PdfWriter()
r=PdfReader({self.work+'/parts.pdf'!r})
w.append(r,outline_item='First')
r.close()
del w.pages[0]
w.pages[0].rotate(90)
w.write({self.work+'/one.pdf'!r})
w.insert_page(w.pages[0],0)
w.remove_page(1)
w.write({self.work+'/two.pdf'!r})
try:
    w.encrypt('secret')
except Exception as e:
    print('no encryption')
try:
    w.write({self.work+'/plaintext.pdf'!r})
except Exception as e:
    print('no plaintext')
""", 'Documents')
        self.assertIn('no plaintext',result,result)
        self.assertFalse(os.path.exists(self.work+'/plaintext.pdf'))
        for source in ('one.pdf','two.pdf'):
            src = micropdf._MergeSource(self.read(source), None, micropdf._organism(None))
            try:
                doc = src.doc
                self.assertEqual(len(src.pages),1)
                if source=='one.pdf':
                    root = doc.resolve(doc.catalog()['Outlines'])
                    child = doc.resolve(root['First'])
                    self.assertEqual(child['Title'], b'Second')
                    self.assertEqual(child['Dest'][0].num, src.pages[0][0].num)
                else:
                    self.assertNotIn('Outlines',doc.catalog())
            finally:
                src.close()

    async def test_markdown_boundaries_and_literal_values(self):
        from modules.documents import engine
        from modules.documents.lib import microooxml
        data = ('Item,Value\r\n"раз, два","text ""quoted"""\r\n'
                'Four,=SUM(1)\r\nFive,\\|\r\nSix,<br>\r\nSeven,&#42;\r\n')
        self.put('values.csv',data.encode('utf-16'))
        self.put('merged.html',b'<table><tr><td colspan="2">Text</td></tr></table>')
        result = await self.run_script(f"""
from markitdown import MarkItDown
m=MarkItDown()
md=m.convert({self.work+'/values.csv'!r}).markdown
with open({self.work+'/values.md'!r},'w') as stream:
    stream.write(md)
try:
    m.convert({self.work+'/merged.html'!r})
except Exception as e:
    print('merged refusal',e)
""",'Documents')
        self.assertIn('merged refusal',result,result)
        md=self.read('values.md').decode()
        workbook=engine.create('<workbook><sheet name="Data"><md>'+md+'</md></sheet></workbook>',
                               to='xlsx', markup='html', formulas=True)
        edit=microooxml.open(workbook).edit
        for row, expected in enumerate(['Value','text "quoted"','=SUM(1)','\\|','<br>','&#42;'],1):
            self.assertEqual(edit.get_cell('Data','B'+str(row)),expected)
        with zipfile.ZipFile(io.BytesIO(workbook)) as pkg:
            self.assertIsNone(ET.fromstring(pkg.read('xl/worksheets/sheet1.xml')).find('.//{*}f'))
        doc=engine.create('Intro\n'+md+'\nOutro\n'+md,to='docx')
        with zipfile.ZipFile(io.BytesIO(doc)) as pkg:
            root=ET.fromstring(pkg.read('word/document.xml'))
            self.assertEqual(len(root.findall('.//{*}tbl')),2)
            self.assertIn('Outro',[node.text for node in root.findall('.//{*}t')])

    async def test_empty_merge_keeps_sparse_append_and_all_shift_signs(self):
        path = self.work + '/sparse-append.xlsx'
        result = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
w = Workbook()
s = w.active
s.merge_cells("A1:P16")
s.unmerge_cells("A1:P16")
for i in range(20):
    s.append([i, 1, 2, 3])
assert s.max_row == 20
for op in range(4):
    for amount in [-1, True, "2", 0]:
        try:
            if op == 0:
                s.delete_rows(2, amount)
            elif op == 1:
                s.delete_cols(2, amount)
            elif op == 2:
                s.insert_rows(2, amount)
            else:
                s.insert_cols(2, amount)
        except Exception as error:
            print("rejected", op, amount)
        else:
            assert amount == 0
assert s.max_row == 20 and s.max_column == 4
s.delete_rows(2, 2)
s.insert_cols(2, 2)
s.delete_cols(2, 2)
s.insert_rows(2)
s.delete_rows(2)
s.delete_rows(90)
s.delete_cols(90)
w.save({path!r})
s = load_workbook({path!r}).active
assert s.max_row == 18 and s.max_column == 4
assert s["A1"].value == 0 and s["A2"].value == 3 and s["D18"].value == 3
print("sparse ok")
""", 'Documents')
        self.assertEqual(result.count("rejected"), 12, result)
        self.assertIn('sparse ok', result)
        with zipfile.ZipFile(path) as book:
            sheet = ET.fromstring(book.read('xl/worksheets/sheet1.xml'))
            self.assertEqual(len(sheet.findall('.//{*}c')), 18 * 4)
            self.assertEqual(sheet.find('{*}dimension').get('ref'), 'A1:D18')

    async def test_shift_boundaries_and_retained_handles(self):
        path = self.work + '/sparse.xlsx'
        result = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
w = Workbook()
s = w.active
s["A1"] = "anchor"
s["C3"] = 17
first = s["A1"]
old = s["C3"]
s.delete_rows(2, 0)
assert old.value == 17
s.delete_rows(2)
s.insert_cols(2, 2)
assert first.value == "anchor"
assert s["E2"].value == 17
try:
    old.value = "wrong"
except Exception as error:
    print(error)
s["XFD1048576"] = 91
for mode in range(10):
    try:
        if mode == 0:
            s.delete_rows(2, -1)
        elif mode == 1:
            s.insert_cols(1, True)
        elif mode == 2:
            s["XFE1"] = "wrong"
        elif mode == 3:
            s.cell(1048577, 2, 5)
        elif mode == 4:
            s.insert_rows(3)
        elif mode == 5:
            s.insert_cols(3)
        elif mode == 6:
            s.append([1, 2])
        elif mode == 7:
            s["XFD1"].offset(column=1)
        elif mode == 8:
            s.delete_rows(1048576, 2)
        else:
            s.merge_cells("XFD1:XFE2")
    except Exception as error:
        print("rejected", mode, error)
    else:
        print("unexpected success", mode)
        break
assert s["XFD1048576"].value == 91
s.clear_row(2)
s["D2"] = 23
w.save({path!r})
sheet = load_workbook({path!r}).active
assert sheet["D2"].value == 23 and sheet["E2"].value is None
print("saved")
""", 'Documents')
        self.assertIn("expired", result)
        self.assertEqual(result.count("rejected"), 10, result)
        self.assertIn("saved", result)

    async def test_shift_checks_other_sheets(self):
        path = self.work + '/formula.xlsx'
        result = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
w = Workbook()
s = w.active
s.title = "O'Brien"
s["A3"] = 42
ref = s["A3"]
other = w.create_sheet("Summary")
other["B2"] = "=SUM('O''Brien'!$A$1:A3)"
try:
    s.insert_rows(2)
except Exception as error:
    print(error)
assert ref.value == 42
other["B2"] = "=SUM('O''Brien'!$A$1)"
other["C3"] = '=IF(1,"A3","B2")'
s.insert_rows(2)
w.save({path!r})
w = load_workbook({path!r})
assert w.active["A4"].value == 42
assert w["Summary"]["B2"].value == "=SUM('O''Brien'!$A$1)"
print("done")
""", 'Documents')
        self.assertIn("Summary!B2", result)
        self.assertIn("done", result)

    async def test_worksheet_iterator_reads_one_row_at_a_time(self):
        result = await self.run_script("""
sheet = openpyxl.Workbook().active
assert list(sheet.values) == []
sheet["A1"] = "first"
rows = sheet.iter_rows(max_row=1000000, max_col=2, values_only=True)
for row in rows:
    assert row == ("first", None)
    break
sheet["A2"] = "second"
for row in rows:
    assert row == ("second", None)
    break
assert list(sheet.iter_cols(values_only=True)) == [("first", "second")]
print("verified iterator")
""", 'Documents')
        self.assertIn('verified iterator', result)

    async def test_office_lengths_and_colors_round_trip(self):
        word = self.work + '/units.docx'
        slides = self.work + '/units.pptx'
        result = await self.run_script(f"""
from docx.shared import Pt, Inches, RGBColor
from pptx.util import Cm
length = Pt(72)
assert length.inches == 1 and length.pt == 72 and length.emu == 914400
assert int(length) == 914400 and length.twips == 1440
assert length + 1 == 914401 and 2 * length == length * 2
assert length == Inches(1) and length / 2 == 457200
color = RGBColor(17, 34, 51)
assert list(color) == [17, 34, 51] and color[1] == 34
doc = docx.Document()
run = doc.add_paragraph().add_run("Color")
run.font.size = Pt(12)
run.font.color.rgb = color
doc.sections[0].left_margin = Cm(2.54)
doc.save({word!r})
doc = docx.Document({word!r})
run = doc.paragraphs[0].runs[0]
assert run.font.size.pt == 12 and doc.sections[0].left_margin.inches == 1
assert str(run.font.color.rgb) == "112233"
prs = pptx.Presentation()
prs.slide_width = Pt(960)
layouts = prs.slide_layouts
layout = layouts.get_by_name(layouts[0].name)
assert layouts.index(layout) == 0
assert layouts.get_by_name("missing", 42) == 42
assert prs.slide_masters[0].slide_layouts[0].name == layout.name
slide = prs.slides.add_slide(layout)
shape = slide.shapes.add_textbox(Inches(1), Pt(10), Inches(3), Pt(40))
shape.text = "Color"
run = shape.text_frame.paragraphs[0].runs[0]
run.font.size = Pt(16)
run.font.color.rgb = color
prs.save({slides!r})
prs = pptx.Presentation({slides!r})
shape = prs.slides[0].shapes[-1]
assert prs.slide_width.pt == 960 and shape.left.inches == 1
run = shape.text_frame.paragraphs[0].runs[0]
assert run.font.size.pt == 16 and str(run.font.color.rgb) == "112233"
print("verified units and colors")
""", 'Documents')
        self.assertIn('verified units and colors', result)

    async def test_pptx_fit_text_uses_frame_geometry_and_preserves_links(self):
        path = self.work + '/fit.pptx'
        svg = self.work + '/fit.svg'
        result = await self.run_script(f"""
from pptx.util import Pt
p = pptx.Presentation()
slide = p.slides.add_slide(p.slide_layouts[6])
for i, text in enumerate(["Short", "several words must wrap inside this small box"]):
    frame = slide.shapes.add_textbox(Pt(10), Pt(10 + 60*i), Pt(115), Pt(50)).text_frame
    frame.text = text
    frame.paragraphs[0].runs[0].hyperlink.address = "https://example.org"
    frame.fit_text("Arial", max_size=24, bold=True, italic=True)
p.save({path!r})
p = pptx.Presentation({path!r})
sizes = []
for shape in p.slides[0].shapes:
    frame = shape.text_frame
    run = frame.paragraphs[0].runs[0]
    assert frame.word_wrap and frame.auto_size == 0
    assert run.font.bold and run.font.italic and run.font.name == "Arial"
    assert run.hyperlink.address == "https://example.org"
    sizes.append(run.font.size.pt)
assert sizes[0] == 24 and 1 < sizes[1] < 24
doctools.render({path!r}, {svg!r})
print("verified fit")
""", 'Documents')
        self.assertIn('verified fit', result)
        with open(svg, encoding='utf-8') as stream:
            lines = ET.parse(stream).getroot().findall('.//{*}text')
        text = ' '.join(''.join(line.itertext()) for line in lines)
        self.assertGreater(len(lines), 2)
        for line in lines:
            xs = list(map(float, line.get('x').split()))
            self.assertGreaterEqual(min(xs), 7.2)
            self.assertLess(max(xs), 115 - 7.2)
            self.assertTrue(3.6 < float(line.get('y')) <= 50 - 3.6)
        for word in ('Short', 'several', 'small', 'box'):
            self.assertIn(word, text)

    async def test_fit_text_on_inherited_shape_and_merged_cell(self):
        path = self.work + '/fit-inherited.pptx'
        result = await self.run_script(f"""
from pptx.util import Pt
from pptx.oxml import OxmlElement
p = pptx.Presentation()
layout = p.slide_layouts[1]
auto = OxmlElement("a:normAutofit")
auto.set("fontScale", "50000")
layout.placeholders[0].text_frame.element.find("a:bodyPr").append(auto)
slide = p.slides.add_slide(layout)
title = slide.shapes.title
title.text = "Inherited title"
title.text_frame.fit_text(max_size=20)
table = slide.shapes.add_table(1, 2, Pt(10), Pt(80), Pt(150), Pt(50)).table
cell = table.cell(0, 0)
cell.merge(table.cell(0, 1))
cell.text = "Top line" + chr(10) + "Bottom line"
cell.text_frame.fit_text(max_size=30)
p.save({path!r})
p = pptx.Presentation({path!r})
slide = p.slides[0]
assert slide.shapes.title.text_frame.paragraphs[0].runs[0].font.size.pt == 20
cell = slide.shapes[-1].table.cell(0, 0)
sizes = [para.runs[0].font.size.pt for para in cell.text_frame.paragraphs]
assert sizes[0] == sizes[1] and 1 < sizes[0] < 30
doctools.render({path!r}, {self.work + "/inherited.svg"!r})
print("verified inherited and merged")
""", 'Documents')
        self.assertIn('verified inherited and merged', result)
        lines = ET.parse(self.work + '/inherited.svg').getroot().findall('.//{*}text')
        title = next(line for line in lines if 'Inherited' in ''.join(line.itertext()))
        self.assertEqual(float(title.get('font-size')), 20)

    async def test_fit_text_formats_field_break_and_empty_paragraph(self):
        path = self.work + '/fields.pptx'
        result = await self.run_script(f"""
from pptx.util import Pt
from pptx.oxml import OxmlElement
p = pptx.Presentation()
slide = p.slides.add_slide(p.slide_layouts[6])
frame = slide.shapes.add_textbox(Pt(10), Pt(10), Pt(100), Pt(60)).text_frame
para = frame.paragraphs[0]
field = OxmlElement("a:fld")
field.set("id", "{{B4C31CFD-3D61-4504-BDE5-099FDFBB1EF3}}")
field.set("type", "slidenum")
field.append(OxmlElement("a:t"))
para.element.insert(0, field)
para.add_line_break()
frame.add_paragraph()
frame.fit_text("Arial", max_size=30, italic=True)
p.save({path!r})
print("verified fields")
""", 'Documents')
        self.assertIn('verified fields', result)
        with zipfile.ZipFile(path) as archive:
            root = ET.fromstring(archive.read('ppt/slides/slide1.xml'))
        body = root.find('.//{*}txBody')
        props = [body.find('.//{*}fld/{*}rPr'), body.find('.//{*}br/{*}rPr'),
                 *body.findall('./{*}p/{*}endParaRPr')]
        self.assertEqual(len(props), 4)
        self.assertEqual(len({node.get('sz') for node in props}), 1)
        for node in props:
            self.assertEqual(node.get('i'), '1')
            self.assertEqual(node.find('{*}latin').get('typeface'), 'Arial')

    async def test_fit_text_refusal_preserves_original_formatting(self):
        result = await self.run_script("""
from pptx.util import Pt
p = pptx.Presentation()
s = p.slides.add_slide(p.slide_layouts[6])
frame = s.shapes.add_textbox(Pt(10), Pt(10), Pt(3), Pt(3)).text_frame
frame.text = "Keep this"
run = frame.paragraphs[0].runs[0]
run.font.size = Pt(19)
run.font.name = "Arial"
frame.word_wrap = False
frame.auto_size = 1
try:
    frame.fit_text(max_size=18)
except Exception as error:
    print(str(error))
try:
    frame.fit_text(font_file="custom.ttf")
except Exception as error:
    print(str(error))
assert run.font.size.pt == 19 and run.font.name == "Arial"
assert frame.auto_size == 1 and frame.word_wrap == False
print("verified original")
""", 'Documents')
        self.assertIn('cannot fit the text at 1 point', result)
        self.assertIn('omit font_file', result)
        self.assertIn('verified original', result)

    async def test_theme_follows_slide_layout_and_master(self):
        path = self.work + '/theme.pptx'
        result = await self.run_script(f"""
p = pptx.Presentation()
slide = p.slides.add_slide(p.slide_layouts[0])
def accent(slide):
    theme = slide.slide_layout.slide_master.element.related_part_by_type("theme")
    return theme.find("a:themeElements").find("a:clrScheme").find("a:accent1").find("a:srgbClr")
accent(slide).set("val", "13579B")
p.save({path!r})
p = pptx.Presentation({path!r})
assert accent(p.slides[0]).get("val") == "13579B"
print("verified master theme")
""", 'Documents')
        self.assertIn('verified master theme', result)

    async def test_default_layout_uses_master_order_in_presentation(self):
        path = self.work + '/masters.pptx'
        await self.run_script(f"pptx.Presentation().save({path!r})", 'Documents')
        with zipfile.ZipFile(path) as archive:
            parts = {name: archive.read(name) for name in archive.namelist()}

        # A second master with one layout and its own theme. Its relationship
        # comes last, while its entry in the presentation comes first.
        def update(name, change):
            root = ET.fromstring(parts[name])
            change(root)
            parts[name] = ET.tostring(root, encoding="utf-8")

        def prepend_master(root):
            listing = root.find('{*}sldMasterIdLst')
            old = listing[0]
            key = next(k for k in old.attrib if k.endswith('}id'))
            listing.insert(0, ET.Element(old.tag, {'id': '2147483700', key: 'rIdCustomMaster'}))

        update('ppt/presentation.xml', prepend_master)
        def add_master_rel(root):
            original = next(child for child in root if child.get('Type').endswith('/slideMaster'))
            ET.SubElement(root, original.tag, Id='rIdCustomMaster', Type=original.get('Type'),
                          Target='slideMasters/custom.xml')

        update('ppt/_rels/presentation.xml.rels', add_master_rel)
        copies = {'ppt/slideMasters/slideMaster1.xml': 'ppt/slideMasters/custom.xml',
                  'ppt/slideLayouts/slideLayout1.xml': 'ppt/slideLayouts/custom.xml',
                  'ppt/theme/theme1.xml': 'ppt/theme/custom.xml'}
        types = ET.fromstring(parts['[Content_Types].xml'])
        for original, copy in copies.items():
            parts[copy] = parts[original]
            entry = next(child for child in types if child.get('PartName') == '/' + original)
            ET.SubElement(types, entry.tag, ContentType=entry.get('ContentType'), PartName='/' + copy)
        parts['[Content_Types].xml'] = ET.tostring(types)
        def first_layout_only(root):
            listing = root.find('{*}sldLayoutIdLst')
            del listing[1:]
        update('ppt/slideMasters/custom.xml', first_layout_only)
        update('ppt/slideLayouts/custom.xml', lambda root: root.find('{*}cSld').set('name', 'Custom layout'))
        rels = ET.fromstring(parts['ppt/slideMasters/_rels/slideMaster1.xml.rels'])
        for rel in list(rels):
            if rel.get('Target').endswith(('/slideLayout1.xml', '/theme1.xml')):
                rel.set('Target', rel.get('Target').rsplit('/', 1)[0] + '/custom.xml')
            else:
                rels.remove(rel)
        parts['ppt/slideMasters/_rels/custom.xml.rels'] = ET.tostring(rels)
        parts['ppt/slideLayouts/_rels/custom.xml.rels'] = parts[
            'ppt/slideLayouts/_rels/slideLayout1.xml.rels'].replace(b'slideMaster1.xml', b'custom.xml')
        with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name, data in parts.items():
                archive.writestr(name, data)

        result = await self.run_script(f"""
p = pptx.Presentation({path!r})
assert p.slide_layouts[0].name == "Custom layout"
slide = p.slides.add_slide(p.slide_layouts[0])
p.save({path!r})
p = pptx.Presentation({path!r})
master = p.slides[0].slide_layout.slide_master
assert master.element.related_part_by_type("theme").partname == "ppt/theme/custom.xml"
assert p.slide_masters[1].element.related_part_by_type("theme").partname == "ppt/theme/theme1.xml"
print("verified ordered masters")
""", 'Documents')
        self.assertIn('verified ordered masters', result)

    async def test_sheet_hyperlink_edits_and_copies_use_owner_relationships(self):
        path = self.work + '/links.xlsx'
        result = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.hyperlink import Hyperlink
book = Workbook()
sheet = book.active
other = book.create_sheet("Other")
sheet["B2"] = "Read"
sheet["B2"].hyperlink = Hyperlink(ref="B2", target="https://example.org/first", tooltip="Report")
link = sheet["B2"].hyperlink
link.target = "https://example.org/report?a=1&b=2"
link.location = "section"
other["A1"].hyperlink = link
sheet["A2"].hyperlink = Hyperlink(ref="A2", location="Other!A1")
book.save({path!r})
book = load_workbook({path!r})
link = book["Other"]["A1"].hyperlink
assert link.ref == "A1" and link.tooltip == "Report"
assert link.target == "https://example.org/report?a=1&b=2" and link.location == "section"
assert book.active["A2"].hyperlink.target is None
assert book.active["A2"].value == "Other!A1"
assert book.active["B2"].value == "Read"
book.active["B2"].hyperlink = None
book.save({path!r})
print("verified")
""", 'Documents')
        self.assertIn('verified', result)
        with zipfile.ZipFile(path) as book:
            sheet = ET.fromstring(book.read('xl/worksheets/sheet1.xml'))
            self.assertEqual([link.get('ref') for link in sheet.findall('./{*}hyperlinks/{*}hyperlink')], ['A2'])
            rels = ET.fromstring(book.read('xl/worksheets/_rels/sheet1.xml.rels'))
            self.assertFalse(any(rel.get('Type').endswith('/hyperlink') for rel in rels))

    async def test_rejected_excel_hyperlink_keeps_original_after_save(self):
        path = self.work + '/link.xlsx'
        result = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
wb = Workbook()
cell = wb.active["A1"]
cell.value = "Report"
cell.hyperlink = "https://example.org/report"
try:
    cell.hyperlink = 42
except Exception:
    print("rejected")
wb.save({path!r})
cell = load_workbook({path!r}).active["A1"]
print(cell.value)
""", 'Documents')
        self.assertIn("rejected", result)
        self.assertIn("Report", result)
        with zipfile.ZipFile(path) as book:
            sheet = ET.fromstring(book.read('xl/worksheets/sheet1.xml'))
            link, = sheet.findall('./{*}hyperlinks/{*}hyperlink')
            self.assertEqual(link.get('ref'), 'A1')
            rels = ET.fromstring(book.read('xl/worksheets/_rels/sheet1.xml.rels'))
            rid, = [v for k, v in link.attrib.items() if k.endswith('}id')]
            self.assertEqual(next(r for r in rels if r.get('Id') == rid).get('Target'),
                             'https://example.org/report')

    async def test_formula_and_literal_with_identical_text_survive_the_facade(self):
        path = self.work + '/mixed cells.xlsx'
        table = ('<table><tr><td><span>=</span>SUM(1,2)</td>'
                 '<td style="-x-type:text">=SUM(1,2)</td></tr></table>')
        book = '<workbook><sheet name="Base">' + table + '</sheet></workbook>'
        result = await self.run_script(f"""
from openpyxl import load_workbook
path = {path!r}
doctools.create(path, html={book!r})
assert load_workbook(path).active["A1"].data_type == "s"
doctools.create(path, html={book!r}, formulas=True)
doctools.append(path, path, {table!r}, sheet="New", formulas=True)
cached = load_workbook(path, data_only=True).active
assert cached["A1"].value is None and cached["A1"].data_type != "f"
assert cached["B1"].value == "=SUM(1,2)" and cached["B1"].data_type == "s"
wb = load_workbook(path)
for sheet in [wb["Base"], wb["New"]]:
    assert sheet["A1"].value == sheet["B1"].value == "=SUM(1,2)"
    assert sheet["A1"].data_type == "f"
    assert sheet["B1"].data_type == "s"
wb.active["C1"].set_text("=SUM(1,2)")
wb.save(path)
assert load_workbook(path).active["C1"].data_type == "s"
"verified types"
""", 'Documents')
        self.assertIn('verified types', result)
        with zipfile.ZipFile(io.BytesIO(self.read('mixed cells.xlsx'))) as book:
            for name in ('sheet1.xml', 'sheet2.xml'):
                sheet = ET.fromstring(book.read('xl/worksheets/' + name))
                self.assertEqual([(c.get('r'), c.findtext('{*}f')) for c in sheet.findall('.//{*}c')
                                  if c.find('{*}f') is not None], [('A1', 'SUM(1,2)')])

    async def test_formula_writes_from_a_script(self):
        path = self.work + '/formula.xlsx'
        frag = '<md>| =SUM(1,2) |</md>'
        book = '<workbook><sheet name="Base">' + frag + '</sheet></workbook>'
        result = await self.run_script(f"""
from openpyxl import load_workbook
doctools.create({path!r}, html={book!r})
wb = load_workbook({path!r})
ws = wb.active
ws["B1"] = "=SUM(1,2)"
ws["C1"].set_text("=SUM(1,2)")
wb.save({path!r})
""", 'Documents')
        with zipfile.ZipFile(io.BytesIO(self.read('formula.xlsx'))) as z:
            xml = ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
            formulas = [c.get('r') for c in xml.findall('.//{*}c') if c.find('{*}f') is not None]
            self.assertEqual(formulas, ['B1'], result)
        for script, reason in (
                (f'doctools.create({path!r}, html={book!r}, formulas="false")', 'True or False'),
                (f'doctools.append({path!r}, {path!r}, {frag!r}, sheet="New", formulas="false")', 'True or False'),
                (f'doctools.append({path!r}, {path!r}, {frag!r}, sheet="New")', 'formulas=True'),
                ('ws["B1"] = "=INDIRECT(A1)"', 'INDIRECT'),
                ('ws["B1"].element.find("x:f").text = "INDIRECT(A1)"', 'INDIRECT')):
            original = self.read('formula.xlsx')
            result = await self.run_script(f'from openpyxl import load_workbook\nwb = load_workbook({path!r})'
                                           f'\nws = wb.active\n{script}\nwb.save({path!r})', 'Documents')
            self.assertIn(reason, result)
            self.assertEqual(original, self.read('formula.xlsx'))
        result = await self.run_script(f'doctools.append({path!r}, {path!r}, {frag!r}, sheet="New", formulas=True)', 'Documents')
        with zipfile.ZipFile(io.BytesIO(self.read('formula.xlsx'))) as z:
            self.assertEqual(ET.fromstring(z.read('xl/worksheets/sheet2.xml')).findtext('.//{*}f'), 'SUM(1,2)', result)

    async def test_existing_foreign_formula_survives_an_unrelated_worksheet_edit(self):
        from modules.documents import engine
        markup = '<workbook><sheet name="Data"><md>| =SUM(1,2) |</md></sheet></workbook>'
        base = engine.create(markup, to='xlsx', markup='html', formulas=True)
        foreign = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(base)) as source, zipfile.ZipFile(foreign, 'w') as target:
            for name in source.namelist():
                data = source.read(name)
                if name == 'xl/worksheets/sheet1.xml':
                    data = data.replace(b'<f>SUM(1,2)</f>', b'<f>OTHERFUNC(1,2)</f><v>42</v>')
                target.writestr(name, data)
        path = self.work + '/foreign.xlsx'
        self.put('foreign.xlsx', foreign.getvalue())
        result = await self.run_script(f"""
from openpyxl import load_workbook
wb = load_workbook({path!r})
ws = wb.active
ws["B1"] = "Updated"
print(ws["A1"].element.find("x:f").text)
wb.save({path!r})
""", 'Documents')
        self.assertIn('OTHERFUNC(1,2)', result)
        with zipfile.ZipFile(path) as z:
            cell = ET.fromstring(z.read('xl/worksheets/sheet1.xml')).find('.//{*}c[@r="A1"]')
            self.assertEqual(cell.findtext('{*}f'), 'OTHERFUNC(1,2)')
            self.assertEqual(cell.findtext('{*}v'), '42')

    async def test_changing_a_formula_invalidates_its_cached_result(self):
        from modules.documents import engine
        markup = '<workbook><sheet name="Data"><md>| =SUM(1,2) |</md></sheet></workbook>'
        base = engine.create(markup, to='xlsx', markup='html', formulas=True)
        part = 'xl/worksheets/sheet1.xml'
        fixture = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(base)) as source, zipfile.ZipFile(fixture, 'w') as target:
            for name in source.namelist():
                data = source.read(name)
                if name == part:
                    root = ET.fromstring(data)
                    cell = root.find('.//{*}c[@r="A1"]')
                    cell.set('t', 'str')
                    value = cell.find('{*}v')
                    if value is None:
                        value = ET.SubElement(cell, cell.tag[:-1] + 'v')
                    value.text = 'cached'
                    data = ET.tostring(root, encoding='utf-8')
                target.writestr(name, data)
        path = self.work + '/cache.xlsx'
        for change, formula, cached in (
                ('cell.element.find("x:f").text = "SUM(3,4)"', 'SUM(3,4)', None),
                ('cell.value = "=SUM(3,4)"', 'SUM(3,4)', None),
                ('cell.element.find("x:f").text = "SUM(1,2)"', 'SUM(1,2)', 'cached'),
                ('cell.element.set("s", "0")', 'SUM(1,2)', 'cached')):
            with self.subTest(change=change):
                self.put('cache.xlsx', fixture.getvalue())
                result = await self.run_script(f"""
from openpyxl import load_workbook
wb = load_workbook({path!r})
cell = wb.active["A1"]
{change}
wb.save({path!r})
reopened = load_workbook({path!r}, data_only=True)
assert reopened.active["A1"].value == {cached!r}
print("cache verified")
""", 'Documents')
                self.assertIn('cache verified', result)
                with zipfile.ZipFile(path) as saved:
                    cell = ET.fromstring(saved.read(part)).find('.//{*}c[@r="A1"]')
                    self.assertEqual(cell.findtext('{*}f'), formula)
                    self.assertEqual(cell.findtext('{*}v'), cached)
                    self.assertEqual(cell.get('t'), 'str' if cached else None)

    async def test_svg_picture_in_word_and_powerpoint(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10"><circle cx="5" cy="5" r="4"/></svg>'
        self.put('test image.svg', svg)
        path = self.work + '/test image.svg'
        for ext, setup, call, part in (
                ('docx', 'from docx import Document\nd = Document()', 'd.add_picture', 'word/document.xml'),
                ('pptx', 'from pptx import Presentation\nd = Presentation()\ns = d.slides.add_slide(d.slide_layouts[0])',
                 's.shapes.add_picture', 'ppt/slides/slide1.xml')):
            xy = ', 0, 0' if ext == 'pptx' else ''
            for mode in ('raster', 'vector'):
                out = self.work + '/out.' + ext
                option = ', svg="vector"' if mode == 'vector' else ''
                result = await self.run_script(f'{setup}\n{call}({path!r}{xy}, width=914400{option})\nd.save({out!r})', 'Documents')
                self.assertTrue(os.path.exists(out), result)
                with zipfile.ZipFile(out) as z:
                    picture = ET.fromstring(z.read(part))
                    self.assertEqual(len(picture.findall('.//{*}svgBlip')), int(mode == 'vector'), result)
                    media = [z.read(n) for n in z.namelist() if '/media/' in n]
                    self.assertEqual(svg in media, mode == 'vector')
                    png, = [b for b in media if b.startswith(b'\x89PNG')]
                    self.assertEqual(int.from_bytes(png[16:20], 'big'), 2 * int.from_bytes(png[20:24], 'big'))
                os.unlink(out)

    async def test_second_placeholder_uses_its_own_layout_geometry(self):
        result = await self.run_script(f"""
from pptx import Presentation
p = Presentation()
layout = p.slide_layouts[3]
s = p.slides.add_slide(layout)
left = s.placeholders[1]
right = s.placeholders[2]
print(left.left, right.left)
right.top = 123456
p.save({self.work + '/geometry.pptx'!r})
p = Presentation({self.work + '/geometry.pptx'!r})
print(p.slides[0].placeholders[2].left, p.slides[0].placeholders[2].top)
""", 'Documents')
        self.assertIn('457200 4648200', result)
        self.assertIn('4648200 123456', result)

    async def test_move_sheet_preserves_active_sheet_and_local_name_scope(self):
        from modules.documents import engine
        from tests.stand.documents.test_office_package import archive, members
        markup = '<workbook><sheet name="First"/><sheet name="Second"/></workbook>'
        parts = members(engine.create(markup, to='xlsx', markup='html'))
        part = 'xl/workbook.xml'
        parts[part] = parts[part].replace(b'</sheets>', b'</sheets><definedNames>'
                                          b'<definedName name="LocalNumber" localSheetId="1">7</definedName>'
                                          b'</definedNames>')
        path = self.work + '/scoped.xlsx'
        self.put('scoped.xlsx', archive(parts))
        result = await self.run_script(f"""
from openpyxl import load_workbook
wb = load_workbook({path!r})
wb.active = wb["Second"]
wb.move_sheet(wb["Second"], offset=-1)
wb.save({path!r})
print(load_workbook({path!r}).active.title)
""", 'Documents')
        self.assertIn('Second', result)
        xml = ET.fromstring(members(self.read('scoped.xlsx'))[part])
        names = [s.get('name') for s in xml.findall('.//{*}sheet')]
        self.assertEqual(names, ['Second', 'First'])
        local = xml.find('.//{*}definedName')
        self.assertEqual((names[int(local.get('localSheetId'))], local.text), ('Second', '7'))

    async def test_sheet_copy_preserves_relationships_and_independent_tables(self):
        from modules.documents import engine
        from tests.stand.documents.test_office_package import OFFICE, RELS, archive, members
        raw = engine.create('<workbook><sheet name="Sales"><table name="SalesData"><tr><th>Month</th></tr>'
                            '<tr><td>June</td></tr></table></sheet></workbook>', markup='html', to='xlsx')
        parts = members(raw)
        sheet_rel = 'xl/worksheets/_rels/sheet1.xml.rels'
        edges = ET.fromstring(parts[sheet_rel])
        ET.SubElement(edges, '{%s}Relationship' % RELS, Id='link', Type=OFFICE+'/hyperlink',
                      Target='https://example.org/sales', TargetMode='External')
        ET.SubElement(edges, '{%s}Relationship' % RELS, Id='imageDrawing', Type=OFFICE+'/drawing',
                      Target='../drawings/drawing1.xml')
        parts[sheet_rel] = ET.tostring(edges)
        sheet = ET.fromstring(parts['xl/worksheets/sheet1.xml'])
        ns = sheet.tag.partition('}')[0]+'}'
        ET.SubElement(ET.SubElement(sheet, ns+'hyperlinks'), ns+'hyperlink', {'ref':'A2','{%s}id'%OFFICE:'link'})
        ET.SubElement(sheet, ns+'drawing', {'{%s}id'%OFFICE:'imageDrawing'})
        parts['xl/worksheets/sheet1.xml'] = ET.tostring(sheet)
        parts['xl/drawings/drawing1.xml'] = ('<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
                                              'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                                              f'xmlns:r="{OFFICE}"><xdr:oneCellAnchor><xdr:pic><xdr:blipFill><a:blip r:embed="pic"/>'
                                              '</xdr:blipFill></xdr:pic></xdr:oneCellAnchor></xdr:wsDr>').encode()
        parts['xl/drawings/_rels/drawing1.xml.rels'] = (f'<Relationships xmlns="{RELS}"><Relationship Id="pic" '
                                                      f'Type="{OFFICE}/image" Target="../media/image1.png"/></Relationships>').encode()
        parts['xl/media/image1.png'] = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aL5sAAAAASUVORK5CYII=')
        self.put('base.xlsx', archive(parts))
        answer = await self.run_script(f"""
from openpyxl import load_workbook
book = load_workbook({self.work+'/base.xlsx'!r})
sheet = book.copy_worksheet(book['Sales'])
sheet['A2'] = 'July'
book.save({self.work+'/copy.xlsx'!r})
""", 'Documents')
        self.assertIn('script ran', answer)
        after = members(self.read('copy.xlsx'))
        for key in parts:
            if key.startswith(('xl/worksheets/', 'xl/tables/', 'xl/drawings/', 'xl/media/')):
                self.assertEqual(parts[key], after[key])
        self.assertEqual(ET.fromstring(after['xl/tables/table2.xml']).get('displayName'), 'SalesData_Copy1')
        copy_edges = {n.get('Id'): n.get('Target') for n in ET.fromstring(after['xl/worksheets/_rels/sheet2.xml.rels'])}
        self.assertEqual(copy_edges['link'], 'https://example.org/sales')
        self.assertEqual(copy_edges['imageDrawing'], '../drawings/drawing2.xml')
        self.assertEqual(ET.fromstring(after['xl/drawings/_rels/drawing2.xml.rels'])[0].get('Target'), '../media/image1.png')

    async def test_chart_edits_preserve_embedded_workbook_after_reopening(self):
        from tests.stand.documents.test_office_package import members
        answer = await self.run_script(f"""
from pptx import Presentation
from pptx.chart.data import CategoryChartData
p = Presentation()
s = p.slides.add_slide(p.slide_layouts[6])
data = CategoryChartData()
data.categories = ['A','B']
data.add_series('Units',[3,8])
ch = s.shapes.add_chart(51,0,0,4000000,2000000,data).chart
ch.element.find('c:chart').find('c:dispBlanksAs').set('val','zero')
p.save({self.work+'/base.pptx'!r})
p = Presentation({self.work+'/base.pptx'!r})
ch = p.slides[0].shapes[0].chart
ch.chart_title.text_frame.text = 'Quarter'
ch.has_legend = True
ch.legend.position = -4107
ch.legend.include_in_layout = True
p.save({self.work+'/edited.pptx'!r})
""", 'Documents')
        self.assertIn('script ran', answer)
        before, after = (members(self.read(k+'.pptx')) for k in ('base','edited'))
        self.assertEqual(before.keys(), after.keys())
        changed = [key for key in before if before[key] != after[key]]
        self.assertEqual(len(changed), 1)
        chart = ET.fromstring(after[changed[0]])
        self.assertEqual(chart.find('.//{*}dispBlanksAs').get('val'), 'zero')
        self.assertEqual(chart.find('.//{*}title//{*}t').text, 'Quarter')
        self.assertEqual(chart.find('.//{*}legend/{*}overlay').get('val'), '1')

    async def test_linked_header_and_explicit_unlink_across_three_sections(self):
        from modules.documents import engine
        markup = '<section><header><p>A</p></header><p>one</p></section><section><p>two</p></section><section><p>three</p></section>'
        raw = engine.create(markup, markup='html', to='docx')
        self.put('three.docx', raw)
        for unlink, expected in ((False, 'B B B'), (True, 'A B B')):
            result = await self.run_script(f"""
from docx import Document
doc = Document({self.work + '/three.docx'!r})
header = doc.sections[1].header
if {unlink}:
    header.is_linked_to_previous = False
header.paragraphs[0].text = 'B'
doc.save({self.work + '/result.docx'!r})
doc = Document({self.work + '/result.docx'!r})
print(" ".join([s.header.paragraphs[0].text for s in doc.sections]))
""", 'Documents')
            self.assertIn(expected, result)
        local = engine.edit(raw, [dict(op='set_header_footer', section=2, kind='header', variant='default',
                                       markup='html', content='<p>B</p>')])[0]
        self.put('local.docx', local)
        result = await self.run_script(f"""
from docx import Document
d = Document({self.work + '/local.docx'!r})
print(" ".join([s.header.paragraphs[0].text for s in d.sections]))
""", 'Documents')
        self.assertIn('A B A', result)

    async def test_inspection_preserves_package_and_inherited_header(self):
        from modules.documents import engine
        from tests.stand.documents.test_office_package import archive, members
        markup = ('<section><header><p>Inherited title</p></header><p>First</p></section>'
                  '<section><p>Second</p></section>')
        parts = members(engine.create(markup, markup='html', to='docx'))
        parts['word/document.xml'] = parts['word/document.xml'].replace(b'xmlns:w=', b'xmlns:word=').replace(b'w:', b'word:')
        self.put('source.docx', archive(parts))
        result = await self.run_script(f"""
from docx import Document
doc = Document({self.work + '/source.docx'!r})
print(len(doc.paragraphs), doc.sections[-1].header.element.partname, doc.sections[-1].header.is_linked_to_previous)
doc.save({self.work + '/word.docx'!r})
""", 'Documents')
        self.assertIn('word/header1.xml True', result)
        self.assertEqual(members(self.read('word.docx')), parts)
        book = members(engine.create('<workbook><sheet name="Data"><table><tr><td>A</td></tr></table></sheet></workbook>',
                                     markup='html', to='xlsx'))
        self.put('source.xlsx', archive(book))
        result = await self.run_script(f"""
from openpyxl import load_workbook
book = load_workbook({self.work + '/source.xlsx'!r})
ws = book.worksheets[0]
print(ws['Z99'].value is None, ws['Z99'].element is None)
book.save({self.work + '/sheet.xlsx'!r})
ws['Z99'].ensure_element().set('s', '0')
book.save({self.work + '/changed.xlsx'!r})
""", 'Documents')
        self.assertIn('True True', result)
        self.assertEqual(members(self.read('sheet.xlsx')), book)
        xml = ET.fromstring(members(self.read('changed.xlsx'))['xl/worksheets/sheet1.xml'])
        self.assertEqual(xml.find('.//{*}c[@r="Z99"]').get('s'), '0')
        self.assertEqual(xml.find('{*}dimension').get('ref'), 'A1:Z99')

    async def test_rejected_office_mutations_and_deleted_sheet_handle(self):
        from tests.stand.documents.test_office_package import members
        result = await self.run_script(f"""
from docx import Document
from openpyxl import Workbook
d = Document()
p = d.add_paragraph('original')
try:
    p.add_run(' ghost', style='NoSuchStyleAtAll')
except Exception:
    print('refused Word', p.text)
p.add_run(' saved')
d.save({self.work + '/ok.docx'!r})
book = Workbook()
sheet = book.active
sheet['A1'] = 'kept'
try:
    sheet['A1'] = ['wrong type']
except Exception:
    print('refused Excel', sheet['A1'].value)
second = book.create_sheet('Retained')
old = sheet['A1'].element
book.remove(sheet)
new = book.create_sheet('New')
try:
    sheet['C3'] = 'wrong'
except Exception:
    print('old worksheet refused')
try:
    old.set('t', 'b')
except Exception:
    print('old element refused')
book.move_sheet(second, 1)
second['B2'] = 7
book.save({self.work + '/ok.xlsx'!r})
""", 'Documents')
        for message in ('refused Word original', 'refused Excel kept', 'old worksheet refused', 'old element refused'):
            self.assertIn(message, result)
        word = ET.fromstring(members(self.read('ok.docx'))['word/document.xml'])
        self.assertEqual(''.join(n.text or '' for n in word.findall('.//{*}t')), 'original saved')
        sheets = [ET.fromstring(v) for k, v in members(self.read('ok.xlsx')).items() if k.startswith('xl/worksheets/') and k.endswith('.xml')]
        self.assertFalse(any(s.find('.//{*}c[@r="C3"]') is not None for s in sheets))
        self.assertEqual([s.find('.//{*}c[@r="B2"]/{*}v').text for s in sheets if s.find('.//{*}c[@r="B2"]') is not None], ['7'])

    async def test_published_word_layout_recipe_preserves_read_only_parts(self):
        from pathlib import Path
        from modules.documents import engine

        ref = Path(ROOT, 'modules/documents/.skills/documents-making/references/docx-layout.md')
        recipe = ref.read_text().split('## Revise an existing Word file from a script')[1]
        script = recipe.split('```python\n', 1)[1].split('```', 1)[0]
        source = engine.create('<header><p>Header</p></header><p>Title</p><p>Body</p>', markup='html', to='docx')
        fixture = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(source)) as original, zipfile.ZipFile(fixture, 'w') as archive:
            for name in original.namelist():
                data = original.read(name)
                if name == 'word/header1.xml':
                    header = data.replace(b'"', b"'")
                    data = header
                archive.writestr(name, data)
        self.put('draft.docx', fixture.getvalue())
        prefix = (f'source={self.work + "/draft.docx"!r}\noutput={self.work + "/edited.docx"!r}\n')
        # Read the header in the same object that the published recipe saves.
        script = script.replace('doc = Document(source)', 'doc = Document(source)\nprint(doc.sections[0].header.element.partname)')
        answer = await self.run_script(prefix + script, 'Documents')
        self.assertIn('Title', answer, answer)
        with zipfile.ZipFile(io.BytesIO(self.read('edited.docx'))) as package:
            self.assertEqual(package.read('word/header1.xml'), header)

    async def test_office_xml_survives_saving_each_format(self):
        from xml.etree import ElementTree as ET
        work = self.work
        scripts = {
            'docx': """
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
doc = Document()
footer = doc.sections[0].footer.paragraphs[0]
field = OxmlElement('w:fldSimple')
field.set(qn('w:instr'), 'PAGE')
footer.element.append(field)
doc.save(path)
doc.close()
again = Document(path)
print(again.sections[0].footer.paragraphs[0].element.find(qn('w:fldSimple')).get(qn('w:instr')))
""",
            'pptx': """
from pptx import Presentation
from pptx.oxml.xmlchemy import OxmlElement
import pptx.oxml.ns
prs = Presentation()
slide = prs.slides.add_slide(prs.slide_layouts[6])
box = slide.shapes.add_textbox(0, 0, 2000000, 800000)
box.text = 'Note'
run = box.text_frame.paragraphs[0].runs[0]
props = run.element.find('a:rPr')
if props is None:
    props = OxmlElement('a:rPr')
    run.element.insert(0, props)
props.set('b', '1')
prs.save(path)
again = Presentation(path)
print(again.slides[0].shapes[0].text_frame.paragraphs[0].runs[0].font.bold)
""",
            'xlsx': """
from openpyxl import Workbook, load_workbook
from openpyxl.xml.functions import Element
book = Workbook()
sheet = book.create_sheet("Results")
sheet['A1'] = 7
tag = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}pageSetup'
page = Element(tag)
page.set('orientation', 'landscape')
sheet.element.append(page)
book.save(path)
again = load_workbook(path)
print(again['Results'].element.find(tag).get('orientation'), again['Results']['A1'].value)
""",
        }
        for ext, part, suffix, key, value, printed in (
            ('docx', 'word/footer1.xml', 'fldSimple', '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}instr', 'PAGE', 'PAGE'),
            ('pptx', 'ppt/slides/slide1.xml', 'rPr', 'b', '1', 'True'),
            ('xlsx', 'xl/worksheets/sheet2.xml', 'pageSetup', 'orientation', 'landscape', 'landscape 7'),
        ):
            with self.subTest(format=ext):
                filename = 'result.' + ext
                response = await self.run_script(f'path={work + "/" + filename!r}\n' + scripts[ext], 'Documents')
                self.assertIn(printed, response, response)
                with zipfile.ZipFile(io.BytesIO(self.read(filename))) as archive:
                    root = ET.fromstring(archive.read(part))
                    self.assertTrue(any(node.get(key) == value for node in root.findall('.//{*}' + suffix)))

    async def test_append_refusal_leaves_existing_output_intact(self):
        from modules.documents import engine

        original = engine.create('<workbook><sheet name="Totals"><p>One</p></sheet></workbook>',
                                 markup='html', to='xlsx')
        self.put('totals.xlsx', original)
        path = self.work + '/totals.xlsx'
        script = f'doctools.append({path!r}, {path!r}, "<p>Two</p>", sheet="Totals")'
        answer = await self.run_script(script, 'Documents')
        self.assertIn('sheet name already exists', answer, answer)
        self.assertEqual(self.read('totals.xlsx'), original)

    async def test_append_preserves_source_and_resolves_parts_in_reopened_workbook(self):
        from modules.documents import engine
        for ext, markup, fragment, selector in (
            ('docx', '<p>Original</p>', '<p>New text</p>', ''),
            ('pptx', '<presentation><slide><p>Original</p></slide></presentation>', '<h1>New text</h1>', ', layout="#2"'),
            ('xlsx', '<workbook><sheet name="Old"><p>Original</p></sheet></workbook>',
             '<table name="SalesData" at="C2"><tr><th>Month</th></tr><tr><td>June</td></tr></table>'
             '<print-footer>Page &amp;P</print-footer>', ', sheet="Sales"'),
        ):
            with self.subTest(format=ext):
                raw = engine.create(markup, markup='html', to=ext)
                self.put('original.' + ext, raw)
                src, dst = (f'{self.work}/{name}.{ext}' for name in ('original', 'result'))
                answer = await self.run_script(f'doctools.append({src!r}, {dst!r}, {fragment!r}{selector})', 'Documents')
                self.assertIn('[]', answer, answer)
                self.assertEqual(self.read('original.' + ext), raw)
                text = engine.read(self.read('result.' + ext))['text']
                self.assertIn('Original', text)
                self.assertIn('June' if ext == 'xlsx' else 'New text', text)
        # Address a real table part through the worksheet, edit it and inspect the saved XML.
        response = await self.run_script(f'path={dst!r}\n' + """
from openpyxl import load_workbook
book = load_workbook(path)
sheet = book['Sales']
table = sheet.element.find('x:tableParts').find('x:tablePart')
part = table.related_part(table.get('r:id'))
part.set('displayName', 'JuneSales')
part.set('name', 'JuneSales')
print(part.partname)
book.save(path)
again = load_workbook(path)
node = again['Sales'].element.find('x:tableParts').find('x:tablePart')
print(node.related_part(node.get('r:id')).get('displayName'))
""", 'Documents')
        self.assertIn('JuneSales', response, response)
        with zipfile.ZipFile(io.BytesIO(self.read('result.xlsx'))) as package:
            table_part, = [name for name in package.namelist() if name.startswith('xl/tables/')]
            self.assertIn(b'displayName="JuneSales"', package.read(table_part))

    async def test_documents_facade_writes_docx_and_reads_it_back(self):
        path = f'{self.work}/note.docx'
        text = await self.run_script(f'doc = docx.Document()\ndoc.add_paragraph("Срок договора — год")\n'
                                     f'doc.save("{path}")\n[p.text for p in docx.Document("{path}").paragraphs]',
                                     'Documents')
        self.assertIn('Срок договора — год', text, text)
        self.assertEqual(self.read('note.docx')[:2], b'PK')

    async def test_doctools_create_uses_word_profiles_and_refuses_incomplete_profile(self):
        work = self.work
        pixel = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAIAAAUAAQyuF2kAAAAASUVORK5CYII=')
        self.put('pixel.png', pixel)
        for profile, margin in (('', b'w:left="1134"'), (', style="gost-7.32"', b'w:left="1701"')):
            markdown = f'# Heading\n\nBody.\n\n![]({work}/pixel.png)'
            answer = await self.run_script(f'doctools.create("{work}/out.docx", markdown={markdown!r}{profile})',
                                           'Documents')
            self.assertIn('[]', answer)
            with zipfile.ZipFile(io.BytesIO(self.read('out.docx'))) as package:
                self.assertIn(margin, package.read('word/document.xml'))
                self.assertTrue(any(name.startswith('word/media/') for name in package.namelist()))

        markup = '<presentation><slide><p style="border-bottom:1pt solid red">A</p></slide></presentation>'
        answer = await self.run_script(f'doctools.create("{work}/out.pptx", html={markup!r})', 'Documents')
        self.assertIn('[IGNORED] pptx <p>', answer)

        answer = await self.run_script(
            f'doctools.create("{work}/eskd.docx", markdown="Body", style="gost-2.105-eskd")', 'Documents')
        self.assertIn('ESKD frame and title block', answer)
        self.assertFalse(os.path.exists(os.path.join(work, 'eskd.docx')))

    async def test_documents_facade_adds_relationships_to_the_owner_part(self):
        path = f'{self.work}/links.docx'
        script = (
            'doc = docx.Document()\n'
            'paragraph = doc.add_paragraph("Before ")\n'
            'paragraph.add_hyperlink("Body", "https://example.org/?a=1&b=2", "part")\n'
            'header = doc.sections[0].header\n'
            'header.paragraphs[0].add_hyperlink("Header", "https://example.org/header")\n'
            f'doc.save("{path}")\n'
            f'reopened = docx.Document("{path}")\n'
            'body = reopened.paragraphs[0].hyperlinks[0]\n'
            'head = reopened.sections[0].header.paragraphs[0].hyperlinks[0]\n'
            '[body.text, body.url, head.text, head.url]'
        )
        answer = await self.run_script(script, 'Documents')
        self.assertIn("['Body', 'https://example.org/?a=1&b=2#part', 'Header', 'https://example.org/header']", answer)

    async def test_add_slide_uses_the_selected_layout_in_the_open_package(self):
        engine = importlib.import_module('modules.documents.engine')
        data = engine.create('<presentation><slide><h1>Original</h1><notes>Original notes</notes>'
                             '</slide></presentation>', to='pptx', markup='html')
        relocated = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as original, zipfile.ZipFile(relocated, 'w') as new:
            for part in original.namelist():
                new.writestr(part.replace('slideLayouts/', 'layouts-custom/'),
                             original.read(part).replace(b'slideLayouts/', b'layouts-custom/'))
        self.put('existing.pptx', relocated.getvalue())
        source, output = (f'{self.work}/{name}.pptx' for name in ('existing', 'result'))
        answer = await self.run_script(
            f'p = pptx.Presentation("{source}")\n'
            'slide = p.slides.add_slide(p.slide_layouts[1])\n'
            'slide.shapes.title.text = "Added"\n'
            'slide.shapes.add_textbox(100, 200, 300000, 300000).text = "Box"\n'
            'slide.shapes.add_table(1, 1, 100, 200, 300000, 300000).table.cell(0, 0).text = "Cell"\n'
            f'p.save("{output}")\n'
            f'q = pptx.Presentation("{output}")\n'
            's = q.slides[1]\n'
            '[len(q.slides), s.slide_layout.name == q.slide_layouts[1].name, '
            's.shapes.title.text, s.shapes[2].text, s.shapes[3].table.cell(0, 0).text]',
            'Documents')
        self.assertIn("[2, True, 'Added', 'Box', 'Cell']", answer)
        with zipfile.ZipFile(relocated) as old, zipfile.ZipFile(io.BytesIO(self.read('result.pptx'))) as new:
            for part in old.namelist():
                if part.startswith(('ppt/slides/', 'ppt/notesSlides/', 'ppt/theme/',
                                    'ppt/layouts-custom/', 'ppt/slideMasters/')):
                    self.assertEqual(new.read(part), old.read(part), part)

        answer = await self.run_script(
            f'p = pptx.Presentation("{source}")\n'
            f'other = pptx.Presentation("{source}")\n'
            'p.slides.add_slide(other.slide_layouts[1])', 'Documents')
        self.assertIn('layout belongs to another presentation', answer)

    async def test_documents_read_and_edit_the_way_a_model_writes(self):
        """Скрипт так, как его пишет модель (фасад под TyphonHeavy 0.11, трасса `obsidian` 09.11): `from … import`,
        ячейки по адресу, правка открытого файла, docx → pdf и чтение pdf, сборка и чтение pptx."""
        work = self.work
        script = ('from openpyxl import Workbook, load_workbook\n'
                  'from openpyxl.styles import Font\n'
                  'import docx\n'
                  'from docx.shared import Pt\n'
                  'import pypdf\n'
                  'from pptx import Presentation\n'
                  'wb = Workbook()\n'
                  'ws = wb.active\n'
                  'ws["A1"] = "name"\n'
                  'ws["A1"].font = Font(bold=True)\n'
                  'ws["B1"] = 10\n'
                  f'wb.save("{work}/t.xlsx")\n'
                  f'wb = load_workbook("{work}/t.xlsx")\n'
                  'ws = wb.active\n'
                  'ws["B1"] = ws["B1"].value + 5\n'
                  f'wb.save("{work}/t.xlsx")\n'
                  f'rows = [list(row) for row in load_workbook("{work}/t.xlsx").active.iter_rows(values_only=True)]\n'
                  'd = docx.Document()\n'
                  'd.add_heading("Договор", level=1)\n'
                  'run = d.add_paragraph().add_run("Срок договора — год")\n'
                  'run.font.size = Pt(12)\n'
                  f'd.save("{work}/t.docx")\n'
                  f'd = docx.Document("{work}/t.docx")\n'
                  'd.add_paragraph("Добавлено правкой")\n'
                  f'd.save("{work}/t.docx")\n'
                  f'doctools.to_pdf("{work}/t.docx", "{work}/t.pdf")\n'
                  f'reader = pypdf.PdfReader("{work}/t.pdf")\n'
                  'pdf_text = reader.pages[0].extract_text()\n'
                  'p = Presentation()\n'
                  'slide = p.slides.add_slide(p.slide_layouts[0])\n'
                  'slide.shapes.title.text = "Итоги"\n'
                  f'p.save("{work}/t.pptx")\n'
                  f'titles = [s.shapes.title.text for s in Presentation("{work}/t.pptx").slides]\n'
                  '[rows, "Добавлено правкой" in pdf_text, len(reader.pages), titles]')
        text = await self.run_script(script, 'Documents')
        self.assertIn("[['name', 15]], True, 1, ['Итоги']", text, text)
        for name in ('t.xlsx', 't.docx', 't.pptx'):
            self.assertEqual(self.read(name)[:2], b'PK', name)
        self.assertEqual(self.read('t.pdf')[:5], b'%PDF-')

    async def test_xlsx_color_models_and_tints_round_trip(self):
        path = self.work + '/colors.xlsx'
        result = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, Color
wb = Workbook()
sheet = wb.active
colors = [Color(auto=True), Color(auto=False), Color(indexed=4, tint=0.5), Color(theme=4), Color(rgb="123456", tint=-0.25)]
for i, color in enumerate(colors):
    cell = sheet.cell(i+1, 1)
    cell.value = "Test"
    cell.font = Font(color=color)
wb.save({path!r})
sheet = load_workbook({path!r}).active
for i, color in enumerate(colors):
    saved = sheet.cell(i+1, 1).font.color
    assert (saved.type, saved.value, saved.tint) == (color.type, color.value, color.tint)
assert sheet.cell(1,1).font.color.auto and sheet.cell(1,1).font.color.rgb is None
print("checked all color models")
""", 'Documents')
        self.assertIn('checked all color models', result)
        with zipfile.ZipFile(io.BytesIO(self.read('colors.xlsx'))) as package:
            styles = ET.fromstring(package.read('xl/styles.xml'))
        attrs = [node.attrib for node in styles.findall('.//{*}font/{*}color')]
        self.assertIn({'auto': '0'}, attrs)
        self.assertIn({'rgb': '00123456', 'tint': '-0.25'}, attrs)

    async def test_theme_slots_survive_office_save_and_invalid_rgb_assignment(self):
        from modules.documents import engine
        custom = io.BytesIO()
        source = engine.create('Draft', to='docx')
        with zipfile.ZipFile(io.BytesIO(source)) as template, zipfile.ZipFile(custom, 'w') as package:
            for name in template.namelist():
                data = template.read(name)
                if name.endswith('/theme1.xml'):
                    root = ET.fromstring(data)
                    root.find('.//{*}accent2/{*}srgbClr').set('val', '123456')
                    data = ET.tostring(root, encoding='utf-8')
                package.writestr(name, data)
        self.put('custom.docx', custom.getvalue())
        source = self.work + '/custom.docx'
        word = self.work + '/colors.docx'
        deck = self.work + '/colors.pptx'
        result = await self.run_script(f"""
from docx import Document
from docx.enum.dml import MSO_THEME_COLOR_INDEX
from pptx.enum.dml import MSO_THEME_COLOR
from pptx import Presentation
d = Document({source!r})
c = d.paragraphs[0].runs[0].font.color
c.theme_color = MSO_THEME_COLOR_INDEX.ACCENT_2
try:
    c.rgb = (0, 999, 0)
except Exception:
    pass
d.save({word!r})
c = Document({word!r}).paragraphs[0].runs[0].font.color
assert c.theme_color == MSO_THEME_COLOR_INDEX.ACCENT_2 and str(c.rgb) == "123456"
c.rgb = (17, 34, 51)
assert c.theme_color is None and str(c.rgb) == "112233"
p = Presentation()
slide = p.slides.add_slide(p.slide_layouts[0])
shape = slide.shapes.add_textbox(0, 0, 900000, 400000)
shape.text = "Theme"
c = shape.text_frame.paragraphs[0].runs[0].font.color
c.theme_color = MSO_THEME_COLOR.TEXT_1
p.save({deck!r})
c = Presentation({deck!r}).slides[0].shapes[-1].text_frame.paragraphs[0].runs[0].font.color
assert c.theme_color == MSO_THEME_COLOR.TEXT_1
print("checked colors")
""", 'Documents')
        self.assertIn('checked colors', result)
        with zipfile.ZipFile(io.BytesIO(self.read('colors.pptx'))) as package:
            slide = ET.fromstring(package.read('ppt/slides/slide1.xml'))
            self.assertIsNotNone(slide.find(".//{*}rPr/{*}solidFill/{*}schemeClr[@val='tx1']"))

    async def test_matplotlib_style_context_restores_settings_and_backend_reports_limits(self):
        result = await self.run_script("""
import matplotlib
import matplotlib.pyplot as plt
from matplotlib.style import available, use
assert "ggplot" in available and available == plt.style.available
use("ggplot")
plt.rcParams["figure.dpi"] = 140
with plt.style.context("ggplot"):
    assert plt.rcParams["figure.dpi"] == 140
    plt.rcParams["figure.dpi"] = 160
    try:
        with plt.style.context("clean", after_reset=True):
            assert plt.rcParams["figure.dpi"] == 100
            raise ValueError("exit")
    except ValueError:
        pass
    assert plt.rcParams["figure.dpi"] == 160
assert plt.rcParams["figure.dpi"] == 140
plt.style.use("default")
assert plt.rcParams["figure.dpi"] == 100
matplotlib.use("Agg")
matplotlib.use("TkAgg", force=False)
try:
    matplotlib.use("TkAgg")
except Exception as error:
    print(error)
plt.show(block=False)
print("checked style")
""", 'Matplotlib')
        self.assertIn('backend TkAgg is unavailable', result)
        self.assertIn('checked style', result)

    async def test_matplotlib_selects_figures_and_labels_only_the_chosen_series(self):
        path = self.work + '/chart.svg'
        result = await self.run_script(f"""
fig = plt.figure(7)
ax = fig.add_subplot(111)
selected = ax.bar(["A", "B"], [11, 12], bottom=3, color=["red", "blue"])
other = plt.bar(["A", "B"], [20, 25])
ax.plot(["B", "new category"], [7, 9])
assert "new category" in fig.to_svg() and ">A<" in fig.to_svg()
assert selected.datavalues == [11, 12]
second = plt.figure("details")
plt.barh(["West", "East"], [1, 2])
assert "West" in second.to_svg()
assert plt.figure(7).number == 7
assert len(plt.gcf().axes) == 1
annotations = plt.bar_label(selected, fmt="amount {{:.1f}}", padding=2)
assert annotations[1].get_text() == "amount 15.0"
annotations[1].set_text("second label")
before = fig.to_svg()
fig.tight_layout(pad=2)
after = fig.to_svg()
assert before != after
assert "amount 14.0" in after and "second label" in after and "amount 25.0" not in after
plt.savefig({path!r})
plt.close(7)
assert plt.gcf().number == second.number
assert plt.figure("details").number == second.number
plt.close("all")
assert plt.figure().number == 1
print("verified figures")
""", 'Matplotlib')
        self.assertIn('verified figures', result)
        self.assertIn(b'amount 14.0', self.read('chart.svg'))

    async def test_qr_segments_stream_output_and_decoding(self):
        path = self.work + '/optimized.png'
        output = self.work + '/matrix.txt'
        result = await self.run_script(f"""
data = "abc" + "1234567890"*7 + "def"
original = qrcode.QRCode(mask_pattern=0)
original.add_data(data, optimize=0)
small = qrcode.QRCode(mask_pattern=0)
small.add_data("abc", optimize=0)
small.add_data(data[3:], optimize=8)
assert small.version < original.version
with open({output!r}, "wb") as stream:
    assert small.print_ascii(out=stream) is None
small.make_image().save({path!r})
assert pyzbar.pyzbar.decode({path!r})[0].data == data.encode()
print("verified QR")
""", 'Codes')
        self.assertIn('verified QR', result)
        self.assertIn('█', self.read('matrix.txt').decode())

    async def test_barcode_custom_caption_preserves_encoded_bars(self):
        output = self.work + '/caption'
        result = await self.run_script(f"""
code = barcode.get("ean13", "123456789012")
assert code.get_fullcode()=="1234567890128"
plain = code.render()
custom = code.render(text="Batch <A>")
assert plain != custom
assert code.save({output!r}, text="Batch <A>") == {output + ".svg"!r}
with open({output + "-written.svg"!r}, "wb") as f:
    code.write(f, text="Batch <A>")
with open({output + "-plain.svg"!r}, "wb") as f:
    f.write(plain)
print("verified barcode")
""", 'Codes')
        self.assertIn('verified barcode', result)
        custom = self.read('caption.svg')
        self.assertEqual(custom, self.read('caption-written.svg'))
        actual = ET.fromstring(custom)
        original = ET.fromstring(self.read('caption-plain.svg'))
        self.assertEqual([node.text for node in actual.findall('.//{*}text')], ['Batch <A>'])
        bars = [el.get('d') for el in actual.findall('.//{*}path')]
        # EAN-13, leading 1 selects LLGLGG for the six left digits.
        expected = ("101" "0010011" "0111101" "0011101" "0110001" "0000101" "0010001"
                    "01010" "1001000" "1110100" "1110010" "1100110" "1101100" "1001000" "101")
        spans = [(int(x), int(width)) for path in bars for x, width in re.findall(r'M(\d+) \d+h(\d+)v', path)]
        start = min(x for x, width in spans)
        actual_bits = ''.join('1' if any(x <= pos < x+width for x, width in spans) else '0'
                              for pos in range(start, start+95))
        self.assertEqual(actual_bits, expected)
        self.assertTrue(bars)
        self.assertEqual(bars, [el.get('d') for el in original.findall('.//{*}path')])

    async def test_matplotlib_facade_saves_png(self):
        path = f'{self.work}/plot.png'
        text = await self.run_script(f'plt.plot([1, 2, 3], [3, 1, 2])\nplt.savefig("{path}")\n"ok"', 'Matplotlib')
        self.assertIn('ok', text, text)
        self.assertEqual(self.read('plot.png')[:8], b'\x89PNG\r\n\x1a\n')

    async def test_codes_facade_makes_and_reads_qr(self):
        path = f'{self.work}/qr.png'
        text = await self.run_script(f'qrcode.make("https://example.com/qr").save("{path}")\n'
                                     f'[d.data for d in pyzbar.pyzbar.decode("{path}")]', 'Codes')
        self.assertIn('https://example.com/qr', text, text)

    async def test_pptx_font_exceptions_in_rendered_slide(self):
        from modules.documents import engine
        result = await self.run_script(f"""
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Pt
p=Presentation()
s=p.slides.add_slide(p.slide_layouts[0])
frames=[s.shapes.title.text_frame,
        s.shapes.add_textbox(0,0,5000000,900000).text_frame,
        s.shapes.add_shape(MSO_SHAPE.RECTANGLE,0,1000000,5000000,900000).text_frame,
        s.shapes.add_table(1,1,0,5000000,5000000,900000).table.cell(0,0).text_frame]
for i in range(4):
    a=frames[i].paragraphs[0]
    normal=a.add_run()
    normal.text="Parent"+str(i)
    child=a.add_run()
    child.text="Child"+str(i)
    child.font.bold=False
    child.font.size=Pt(12)
    child.font.color.rgb=RGBColor(90,80,70)
    a.font.bold=True
    a.font.size=Pt(18)
    a.font.color.rgb=RGBColor(10,20,30)
p.save({self.work+'/visible.pptx'!r})
print("saved")
""", 'Documents')
        self.assertIn('saved', result, result)
        pages, count = engine.render(self.read('visible.pptx'), out='svg')
        self.assertEqual(count, 1)
        root = ET.fromstring(pages[0][0])
        labels = {node.text: node for node in root.iter() if node.text}
        for i in range(4):
            parent = labels['Parent'+str(i)]
            child = labels['Child'+str(i)]
            self.assertEqual(parent.get('font-weight'), 'bold')
            self.assertEqual(parent.get('fill'), '#0A141E')
            self.assertEqual(parent.get('font-size'), '18')
            self.assertNotEqual(child.get('font-weight'), 'bold')
            self.assertEqual(child.get('fill'), '#5A5046')
            self.assertEqual(child.get('font-size'), '12')

    async def test_docx_ordered_content_and_live_styles(self):
        pixel = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAIAAAUAAQyuF2kAAAAASUVORK5CYII=')
        self.put('dot.png', pixel)
        result = await self.run_script(f"""
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.enum.style import WD_STYLE_TYPE
d = Document()
assert d.element.body.tag == qn('w:body')
styles = d.styles
other = d.styles
note = styles.add_style('Заметка', WD_STYLE_TYPE.PARAGRAPH)
note.base_style = styles['Normal']
assert 'Заметка' in other
accent = styles.add_style('Accent', WD_STYLE_TYPE.CHARACTER)
accent.font.bold = True
for i in range(5):
    try:
        if i == 0:
            note.base_style = accent
        elif i == 1:
            styles['Normal'].base_style = note
        elif i == 2:
            styles.add_style('Accent', 1)
        elif i == 3:
            note.base_style = Document().styles['Normal']
        else:
            d.element.body.body
    except Exception as e:
        print('expected refusal', i)
assert note.base_style.name == 'Normal'
d.add_heading('Title', 1)
p = d.add_paragraph('Start', style=note)
p.add_hyperlink('Go', 'https://example.org/')
r = p.add_run('End', style=accent)
r.bold = True
r.clear().text = 'End'
assert r.bold and r.style.name == 'Accent'
r.add_picture({self.work+'/dot.png'!r})
r.element.append(OxmlElement('w:lastRenderedPageBreak'))
r.add_text('Tail')
t = d.add_table(2, 2)
c = t.cell(0,0).merge(t.cell(0,1))
c.text = 'Across'
t.cell(1,1).add_table(1,1).cell(0,0).text = 'Inner'
d.sections[0].header.paragraphs[0].text = 'Header'
field = OxmlElement('w:fldSimple')
field.set(qn('w:instr'), 'PAGE')
d.sections[0].footer.paragraphs[0].element.append(field)
d.add_section()
d.add_paragraph('Next', style=note)
d.save({self.work+'/input.docx'!r})
a = Document({self.work+'/input.docx'!r})
assert len(a.iter_inner_content()) == 5
blocks = a.sections[0].iter_inner_content()
assert len(blocks) == 4 and a.sections[1].iter_inner_content()[0].text == 'Next'
assert a.sections[1].header.iter_inner_content()[0].text == 'Header'
parts = blocks[1].iter_inner_content()
assert len(parts) == 3 and parts[1].runs[0].text == 'Go'
items = parts[2].iter_inner_content()
assert items[0] == 'End' and items[1].element.tag == qn('w:drawing')
assert items[2].element.tag == qn('w:lastRenderedPageBreak') and items[3] == 'Tail'
parts[0].text = 'First'
table = blocks[2]
assert table.row_cells(0)[1].grid_span == 2
assert table.column_cells(1)[0].text == 'Across'
inner = table.cell(1,1).iter_inner_content()
assert len(inner) == 3 and inner[1].cell(0,0).text == 'Inner'
inner[1].cell(0,0).text = 'Changed'
a.save({self.work+'/output.docx'!r})
a = Document({self.work+'/output.docx'!r})
assert a.paragraphs[1].text == 'FirstGoEndTail'
assert a.paragraphs[1].hyperlinks[0].address == 'https://example.org/'
assert a.paragraphs[-1].style.base_style.name == 'Normal'
assert a.paragraphs[1].runs[1].style.font.bold
assert a.tables[0].cell(1,1).tables[0].cell(0,0).text == 'Changed'
print('ordered content ok')
""", 'Documents')
        self.assertIn('ordered content ok', result, result)
        self.assertEqual(result.count('expected refusal'), 5, result)
        with zipfile.ZipFile(io.BytesIO(self.read('input.docx'))) as a, zipfile.ZipFile(io.BytesIO(self.read('output.docx'))) as b:
            for name in a.namelist():
                if name.endswith('.rels') or name.startswith(('word/media/', 'word/header', 'word/footer')):
                    self.assertEqual(a.read(name), b.read(name), name)

    async def test_pdf_outline_owners_nested_imports_and_streams(self):
        from modules.documents.lib import micropdf
        result = await self.run_script(f"""
from pypdf import PdfReader, PdfWriter
import PyPDF2
w = PdfWriter()
a = w.add_blank_page(101, 200)
b = w.add_blank_page(202, 200)
parent = w.add_outline_item('Глава', 0)
w.add_outline_item('Повтор', b, parent=parent)
w.add_outline_item('Повтор', 1)
assert w.write({self.work+'/source.pdf'!r}) is None
r = PdfReader({self.work+'/source.pdf'!r})
o = r.outline
assert o[0].title == 'Глава' and o[1][0].title == o[2].title == 'Повтор'
assert [r.get_destination_page_number(v) for v in [o[0],o[1][0],o[2]]] == [0,1,1]
z = PyPDF2.PdfWriter()
z.append(r, outline_item='A')
z.append(r, outline_item='B')
z.append(r, import_outline=False)
for i in range(5):
    try:
        if i == 0:
            z.add_outline_item('bad',0,parent=parent)
        elif i == 1:
            z.add_outline_item('bad',0,parent=o[0])
        elif i == 2:
            z.add_outline_item('bad',6)
        elif i == 3:
            z.add_outline_item('bad',b)
        else:
            r.get_destination_page_number(PdfReader({self.work+'/source.pdf'!r}).outline[0])
    except Exception as e:
        print('expected refusal',i)
p = z.add_outline_item('Removed',0)
z.add_outline_item('Survives',z.pages[3],parent=p)
del z.pages[0]
z.insert_page(r.pages[0],0)
r.close()
with open({self.work+'/merged.pdf'!r},'wb') as stream:
    assert z.write(stream) is None
assert sorted(z.outline_warnings) == ['A','Removed','Глава']
with open({self.work+'/merged.pdf'!r},'rb') as stream:
    q = PyPDF2.PdfReader(stream)
    v = q.outline
    assert [v[0].title,v[1].title,v[2].title,v[4].title] == ['Повтор','Повтор','B','Survives']
    assert [q.get_destination_page_number(i) for i in [v[0],v[1],v[2],v[3][0],v[3][1][0],v[4]]] == [1,1,2,2,3,3]
z.write({self.work+'/again.pdf'!r})
assert len(PdfReader({self.work+'/again.pdf'!r}).outline) == 5
print('outline verified')
""", 'Documents')
        self.assertIn('outline verified', result, result)
        self.assertEqual(result.count('expected refusal'), 5, result)
        src = micropdf._MergeSource(self.read('again.pdf'), None, micropdf._organism(None))
        try:
            root = src.doc.resolve(src.doc.catalog()['Outlines'])
            self.assertEqual(root['Count'], 7)
            first = src.doc.resolve(root['First'])
            last = src.doc.resolve(root['Last'])
            self.assertEqual(first['Dest'][0].num, src.pages[1][0].num)
            self.assertEqual(last['Dest'][0].num, src.pages[3][0].num)
            self.assertEqual(src.doc.resolve(last['Prev'])['Count'], 3)
        finally:
            src.close()

    async def test_pptx_endpoints_and_shape_attachments(self):
        target = self.work + '/ends.pptx'
        result = await self.run_script(f"""
from pptx import Presentation
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.util import Pt
p = Presentation()
slide = p.slides.add_slide(p.slide_layouts[6])
c = slide.shapes.add_connector(MSO_CONNECTOR.ELBOW, Pt(200), Pt(10), Pt(30), Pt(110))
c.adjustments[0] = 0.8
assert c.begin_x.pt == 200 and c.end_y.pt == 110
c.begin_y = c.end_y
assert c.height.emu == 0 and c.begin_x.pt == 200
c.end_x = Pt(260)
assert c.end_x.pt == 260 and c.begin_x.pt == 200
c.begin_x = c.end_x
c.begin_y = Pt(160)
assert c.width.emu == 0 and c.end_y.pt == 110
c.rotation = 90
opposite = [c.end_x.emu, c.end_y.emu]
c.begin_y = Pt(10)
assert opposite == [c.end_x.emu, c.end_y.emu] and c.begin_y.pt == 10
upper = slide.shapes.add_shape(MSO_SHAPE.OVAL, Pt(180), Pt(10), Pt(40), Pt(40))
lower = slide.shapes.add_shape(MSO_SHAPE.OVAL, Pt(10), Pt(150), Pt(40), Pt(40))
c.begin_connect(upper, 4)
c.end_connect(lower, 0)
assert c.begin_y.pt == 50 and c.end_y.pt == 150
upper.left = Pt(220)
upper.width = Pt(80)
lower.top = Pt(130)
assert c.begin_x.pt == 260 and c.end_x.pt == 30 and c.end_y.pt == 130
upper.rotation = 90
assert c.begin_x.pt == 240 and c.begin_y.pt == 30
try:
    c.begin_y = Pt(20)
except Exception as e:
    print('bound refused',e)
c.begin_disconnect()
c.begin_y = Pt(20)
upper.top = Pt(180)
lower.left = Pt(55)
assert c.begin_y.pt == 20 and c.end_x.pt == 75
p.save({target!r})
c = Presentation({target!r}).slides[0].shapes[0]
assert c.rotation == 90 and c.adjustments[0] == 0.8
assert c.begin_y.pt == 20 and c.end_y.pt == 130 and c.end_x.pt == 75
c.end_disconnect()
c.end_x = Pt(12)
assert c.end_x.pt == 12
print('endpoint ok')
""", 'Documents')
        self.assertIn('endpoint ok', result, result)
        self.assertIn('begin_disconnect', result, result)
        with zipfile.ZipFile(target) as package:
            root = ET.fromstring(package.read('ppt/slides/slide1.xml'))
        shape = root.find('.//{*}cxnSp')
        self.assertIsNone(shape.find('.//{*}stCxn'))
        self.assertEqual(shape.find('.//{*}endCxn').attrib, {'id': '4', 'idx': '0'})

    async def test_word_and_sheet_geometry_updates_attached_ends(self):
        word, excel = self.work + '/moved.docx', self.work + '/moved.xlsx'
        result = await self.run_script(f"""
from docx import Document
from openpyxl import Workbook, load_workbook
from pptx.dml.color import RGBColor
from pptx.util import Pt
d = Document()
w = Workbook()
for shapes in [d.add_drawing_canvas(Pt(400),Pt(250)), w.active.drawing_shapes]:
    a = shapes.add_shape('ellipse', Pt(10), Pt(10), Pt(60), Pt(40))
    b = shapes.add_shape('ellipse', Pt(200), Pt(120), Pt(60), Pt(40))
    c = shapes.add_connector('bentConnector3', 0, 0, Pt(180), Pt(110))
    c.begin_connect(a, 4)
    c.end_connect(b, 0)
    c.adjustments[0] = 0.75
    c.line.tail_end = 'triangle'
    c.line.width = Pt(3)
    c.line.color.theme_color = 5
    c.line.compound = 'dbl'
    a.left = Pt(50)
    a.width = Pt(80)
    b.top = Pt(180)
    assert c.left.pt == 90 and c.top.pt == 50
    assert c.width.pt == 140 and c.height.pt == 130
    a.rotation = 90
    assert c.left.pt == 70 and c.top.pt == 30
    a.name = 'A & B'
    a.text = 'Text 1\\nText 2'
    a.fill.solid()
    a.fill.fore_color.rgb = RGBColor(10,20,30)
    for i in [1,2,3]:
        try:
            if i == 1:
                c.text = 'oops'
            elif i == 2:
                c.fill.solid()
            else:
                c.left = Pt(2)
        except Exception as e:
            print('not allowed', i)
d.save({word!r})
w.save({excel!r})
for shapes in [Document({word!r}).drawing_canvases[0], load_workbook({excel!r}).active.drawing_shapes]:
    assert shapes[0].name == 'A & B' and shapes[0].text == 'Text 1\\nText 2'
    assert str(shapes[0].fill.fore_color.rgb) == '0A141E'
    assert shapes[2].line.tail_end == 'triangle' and shapes[2].adjustments[0] == 0.75
    assert shapes[2].line.width.pt == 3 and shapes[2].line.compound == 'dbl'
    assert shapes[2].left.pt == 70 and shapes[2].height.pt == 150
print('frames verified')
""", 'Documents')
        self.assertIn('frames verified', result, result)
        self.assertEqual(result.count('not allowed'), 6, result)
        from modules.documents.lib import microviz
        for path, part in ((word, 'word/document.xml'), (excel, 'xl/drawings/drawing1.xml')):
            with zipfile.ZipFile(path) as package:
                root = ET.fromstring(package.read(part))
            self.assertEqual(root.find('.//{*}stCxn').get('idx'), '4')
            self.assertEqual(root.find('.//{*}endCxn').get('idx'), '0')
            self.assertEqual(root.find('.//{*}ln[@cmpd="dbl"]').get('w'), '38100')
            with open(path, 'rb') as stream:
                svg = microviz.open(stream.read()).pages[0].svg(glyphs='text')
            self.assertIn('#4472C4', str(svg).upper())
            if path == excel:
                anchor = root.findall('{*}absoluteAnchor')[-1]
                self.assertEqual(anchor.find('{*}pos').attrib, anchor.find('.//{*}off').attrib)
                self.assertEqual(anchor.find('{*}ext').attrib, anchor.find('.//{*}xfrm/{*}ext').attrib)

    async def test_sheet_cell_anchors_and_group_coordinates(self):
        from modules.documents.lib import microviz
        result = await self.run_script(f"""
from openpyxl import Workbook
from pptx import Presentation
from pptx.enum.shapes import MSO_CONNECTOR
w = Workbook()
s = w.active
s.row_dimensions[1].height = 30
s.drawing_shapes.add_shape('rect', 0, 0, 300000, 400000)
s.drawing_shapes.add_shape('ellipse', 0, 0, 300000, 400000)
w.save({self.work+'/anchors.xlsx'!r})
p = Presentation()
slide = p.slides.add_slide(p.slide_layouts[6])
c = slide.shapes.add_connector(MSO_CONNECTOR.ELBOW, 200000, 600000, 900000, 300000)
c.adjustments[0] = 0.3
p.save({self.work+'/group.pptx'!r})
print('created')
""", 'Documents')
        self.assertIn('created', result, result)

        def marker(tag, col, row):
            return (f'<xdr:{tag}><xdr:col>{col}</xdr:col><xdr:colOff>0</xdr:colOff>'
                    f'<xdr:row>{row}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:{tag}>').encode()

        def rewrite(filename, part, change):
            out = io.BytesIO()
            with zipfile.ZipFile(io.BytesIO(self.read(filename))) as src, zipfile.ZipFile(out, 'w') as dst:
                for name in src.namelist():
                    data = src.read(name)
                    dst.writestr(name, change(data) if name == part else data)
            self.put('test-' + filename, out.getvalue())

        def anchors(xml):
            shapes = re.findall(rb'<xdr:sp[ >].*?</xdr:sp>', xml, re.S)
            self.assertEqual(len(shapes), 2)
            first = (b'<xdr:oneCellAnchor>' + marker('from', 0, 1) +
                     b'<xdr:ext cx="508000" cy="635000"/>' + shapes[0] +
                     b'<xdr:clientData/></xdr:oneCellAnchor>')
            second = (b'<xdr:twoCellAnchor>' + marker('from', 1, 2) + marker('to', 3, 5) +
                      re.sub(rb'<a:xfrm.*?</a:xfrm>', b'', shapes[1]) +
                      b'<xdr:clientData/></xdr:twoCellAnchor>')
            return re.sub(rb'<xdr:absoluteAnchor>.*</xdr:absoluteAnchor>', first + second, xml, flags=re.S)

        def group(xml):
            return xml.replace(b'<p:cxnSp>', (
                b'<p:grpSp><p:nvGrpSpPr><p:cNvPr id="9" name="Group"/><p:cNvGrpSpPr/><p:nvPr/>'
                b'</p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="1000000" y="500000"/>'
                b'<a:ext cx="2000000" cy="3000000"/><a:chOff x="0" y="0"/>'
                b'<a:chExt cx="1000000" cy="1000000"/></a:xfrm></p:grpSpPr><p:cxnSp>')).replace(
                b'</p:cxnSp>', b'</p:cxnSp></p:grpSp>')

        rewrite('anchors.xlsx', 'xl/drawings/drawing1.xml', anchors)
        rewrite('group.pptx', 'ppt/slides/slide1.xml', group)
        result = await self.run_script(f"""
from openpyxl import load_workbook
from pptx import Presentation
from pptx.util import Pt
w = load_workbook({self.work+'/test-anchors.xlsx'!r})
shapes = w.active.drawing_shapes
a, b = shapes[0], shapes[1]
assert a.top.pt == 30 and a.height.pt == 50 and a.width.pt == 40
height, width = b.height.emu, b.width.emu
assert height > 0 and width > 0
a.top = Pt(120)
b.left = Pt(173)
b.top = Pt(99)
w.save({self.work+'/adjusted.xlsx'!r})
shapes = load_workbook({self.work+'/adjusted.xlsx'!r}).active.drawing_shapes
assert shapes[0].top.pt == 120 and shapes[0].height.pt == 50
assert shapes[1].top.pt == 99 and shapes[1].left.pt == 173
assert shapes[1].height.emu == height and shapes[1].width.emu == width
p = Presentation({self.work+'/test-group.pptx'!r})
c = p.slides[0].shapes[0].shapes[0]
assert c.begin_x.emu == 200000
c.end_x = 100000
p.save({self.work+'/adjusted.pptx'!r})
c = Presentation({self.work+'/adjusted.pptx'!r}).slides[0].shapes[0].shapes[0]
assert c.end_x.emu == 100000 and c.begin_x.emu == 200000 and c.adjustments[0] == 0.3
print('anchors verified')
""", 'Documents')
        self.assertIn('anchors verified', result, result)
        with zipfile.ZipFile(io.BytesIO(self.read('adjusted.xlsx'))) as z:
            root = ET.fromstring(z.read('xl/drawings/drawing1.xml'))
            for tag in ('oneCellAnchor', 'twoCellAnchor'):
                anchor = root.find('{*}' + tag)
                self.assertGreater(int(anchor.findtext('{*}from/{*}row')), 2)
                self.assertGreaterEqual(int(anchor.findtext('{*}from/{*}rowOff')), 0)
        for file in ('test-anchors.xlsx', 'adjusted.xlsx', 'adjusted.pptx'):
            self.assertTrue(microviz.open(self.read(file)).pages[0].scene().items)

    async def test_pptx_group_click_shadow_and_freeform(self):
        path = self.work + '/group.pptx'
        answer = await self.run_script(f"""
from pptx import Presentation
p = Presentation()
s = p.slides.add_slide(p.slide_layouts[6])
g = s.shapes.add_group_shape()
q = g.shapes.add_group_shape()
box = q.shapes.add_shape(1,100,200,50000,50000)
box.text = "hello"
box.click_action.hyperlink.address = 'https://example.org/shared'
r = box.text_frame.paragraphs[0].runs[0]
r.hyperlink.address = box.click_action.hyperlink.address
assert box.shadow.inherit
box.shadow.inherit = False
b = q.shapes.build_freeform(0,0,scale=(1000,2000))
a = b.add_line_segments([(3,4),(-1,4)]).convert_to_shape(5000,6000)
a.name = "Triangle"
assert a.shape_type == 5 and a.width == 4000 and a.height == 8000
assert g.width == 50000
p.save({path!r})
p = Presentation({path!r})
q = p.slides[0].shapes[0].shapes[0]
box = q.shapes[0]
assert not box.shadow.inherit
assert box.click_action.hyperlink.address == 'https://example.org/shared'
box.click_action.hyperlink.address = 'https://example.org/changed'
box.click_action.hyperlink.address = None
assert box.text_frame.paragraphs[0].runs[0].hyperlink.address == 'https://example.org/shared'
box.shadow.inherit = True
assert box.shadow.inherit
q.shapes[1].shadow.inherit = False
q.shapes[1].left = 1200
q.shapes.add_textbox(0,0,100,100).text = 'nested'
assert len(q.shapes) == 3
print('group ok')
p.save({path!r})
""", 'Documents')
        self.assertIn('group ok', answer, answer)
        with zipfile.ZipFile(io.BytesIO(self.read('group.pptx'))) as z:
            xml = ET.fromstring(z.read('ppt/slides/slide1.xml'))
            ids = [n.get('id') for n in xml.findall('.//{*}cNvPr')]
            self.assertEqual(len(set(ids)), len(ids))
            self.assertEqual(len(xml.findall('.//{*}hlinkClick')), 1)
            self.assertEqual(len(xml.findall('.//{*}effectLst')), 1)
            self.assertIsNotNone(xml.find('.//{*}custGeom/{*}pathLst/{*}path/{*}close'))
            self.assertNotIn(b'/changed', z.read('ppt/slides/_rels/slide1.xml.rels'))

    async def test_pptx_live_series_and_xy_chart(self):
        path = self.work + '/series.pptx'
        answer = await self.run_script(f"""
from pptx import Presentation
from pptx.chart.data import CategoryChartData, XyChartData
from pptx.enum.chart import XL_CHART_TYPE
p = Presentation()
s = p.slides.add_slide(p.slide_layouts[6])
data = CategoryChartData()
data.categories = ['A','B']
first = data.add_series('Units')
first.add_data_point(3)
first.add_data_point(None)
data.add_series('Price',[5,8])
ch = s.shapes.add_chart(51,0,0,4000000,2000000,data).chart
assert ch.series[0].values == (3, None)
ch.chart_title.text_frame.text = 'Quarter'
ch.value_axis.maximum_scale = 90
ch.series[0].element.set('test', 'survives')
first.values = [10,20]
assert ch.series[0].values[0] == 3
ch.replace_data(data)
assert ch.series[0].values[0] == 10
xy = XyChartData()
r = xy.add_series('Points')
for x in [1,2,100]:
    r.add_data_point(x,5)
scatter = s.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER,0,2500000,8000000,3500000,xy).chart
assert scatter.series[0].x_values == (1,2,100)
scatter.category_axis.maximum_scale = 200
assert scatter.value_axis.maximum_scale == None
p.save({path!r})
p = Presentation({path!r})
s = p.slides[0]
ch = s.shapes[0].chart
assert ch.series[0].name == 'Units'
assert ch.categories == ('A','B')
assert ch.value_axis.maximum_scale == 90
assert ch.chart_title.text_frame.text == 'Quarter'
assert ch.series[0].element.get('test') == 'survives'
scatter = s.shapes[1].chart
assert scatter.chart_type == XL_CHART_TYPE.XY_SCATTER
assert scatter.series[0].values == (5,5,5)
assert scatter.category_axis.maximum_scale == 200
scatter.replace_data(xy)
ch.replace_data(data)
p.save({path!r})
print("series ok")
""", 'Documents')
        self.assertIn("series ok", answer, answer)
        with zipfile.ZipFile(io.BytesIO(self.read('series.pptx'))) as z:
            for index, cell, expected in ((1,'B2','10'),(2,'A4','100')):
                with zipfile.ZipFile(io.BytesIO(z.read(f'ppt/embeddings/Microsoft_Excel_Worksheet{index}.xlsx'))) as wb:
                    root = ET.fromstring(wb.read('xl/worksheets/sheet1.xml'))
                    self.assertEqual(root.find(f".//{{*}}c[@r='{cell}']/{{*}}v").text, expected)
            xy = ET.fromstring(z.read('ppt/charts/chart2.xml'))
            self.assertEqual(len(xy.findall('.//{*}valAx')), 2)
            self.assertIsNotNone(xy.find('.//{*}scatterChart/{*}ser/{*}xVal/{*}numRef'))

        from modules.documents.lib import microviz
        svg = microviz.open(self.read('series.pptx')).pages[0].svg(glyphs='text')
        points = [float(node.get('cx')) for node in ET.fromstring(svg).findall('.//{*}ellipse')]
        a, b, c = points
        self.assertLess(c - a, 340)
        self.assertAlmostEqual((c-b)/(b-a), 98, delta=0.02)

    async def test_sheet_chart_reference_image_copy_and_remove(self):
        path = self.work + '/images.xlsx'
        self.put('circle.svg', b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 10">'
                 b'<circle cx="5" cy="5" r="4"/></svg>')
        self.put('pixel.png', b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAIAAAUAAQyuF2kAAAAASUVORK5CYII='))
        answer = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
from openpyxl.drawing.image import Image
from openpyxl.chart import Reference, BarChart, LineChart
wb = Workbook()
ws = wb.active
ws.title = "O'Brien"
ws.append(['Label','Sales','Costs'])
ws.append(['Jan',5,4])
ws.append(['Feb',9,7])
ws.drawing_shapes.add_shape('rect',0,0,500,500)
img = Image({self.work+'/circle.svg'!r})
img.width = 120
img.height = 60
ws.add_image(img, 'C5')
chart = BarChart()
chart.title = 'First'
chart.width = 12
chart.add_data(Reference(ws,min_col=2,max_col=3,min_row=1,max_row=3),titles_from_data=True)
chart.set_categories(Reference(ws,min_col=1,min_row=2,max_row=3))
ws.add_chart(chart,'D9')
wb.save({path!r})
wb = load_workbook({path!r})
ws = wb.active
ws.add_image(Image({self.work+'/pixel.png'!r}), 'F4')
chart = LineChart()
chart.add_data(Reference(ws,min_col=2,min_row=2,max_row=3))
ws.add_chart(chart,'E24')
wb.copy_worksheet(ws)
wb.save({self.work+'/both.xlsx'!r})
wb.remove(ws)
wb.save({path!r})
wb = load_workbook({path!r})
assert len(wb.active.drawing_shapes) == 1
wb.save({path!r})
print('images ok')
""", 'Documents')
        self.assertIn('images ok', answer, answer)
        for file, count in [('both.xlsx',2), ('images.xlsx',1)]:
            with zipfile.ZipFile(io.BytesIO(self.read(file))) as z:
                charts = [k for k in z.namelist() if k.startswith('xl/charts/chart')]
                self.assertEqual(len(charts), 2 * count)
                self.assertEqual(len([k for k in z.namelist() if k.startswith('xl/media/')]), 2)
                drawing = ET.fromstring(z.read('xl/drawings/drawing2.xml'))
                self.assertEqual(len(drawing.findall('.//{*}oneCellAnchor')),4)
                ids = [node.get('id') for node in drawing.findall('.//{*}cNvPr')]
                self.assertEqual(len(set(ids)),5)
                anchor = drawing.findall('{*}oneCellAnchor')[1]
                self.assertEqual(anchor.find('{*}from/{*}col').text,'3')
                self.assertEqual(anchor.find('{*}ext').get('cx'),str(12*360000))
                chart = ET.fromstring(z.read('xl/charts/chart3.xml'))
                self.assertEqual(chart.find('.//{*}val/{*}numRef/{*}f').text, "'O''Brien Copy'!$B$2:$B$3")
                self.assertEqual([v.text for v in chart.findall('.//{*}val//{*}v')], ['5','9','4','7'])
                self.assertIn("First", ''.join(chart.itertext()))

    async def test_chart_replacement_preserves_style_and_rejects_foreign_sources(self):
        path = self.work + '/chart.pptx'
        answer = await self.run_script(f"""
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.oxml import OxmlElement
p = Presentation()
slide = p.slides.add_slide(p.slide_layouts[6])
data = CategoryChartData()
data.categories = ['A','B']
data.add_series('first',[10,20])
data.add_series('second',[15,25])
chart = slide.shapes.add_chart(51,0,0,4000000,2000000,data).chart
chart.has_legend = True
ext = OxmlElement('c:extLst')
chart.series[0].element.append(ext)
reordered = CategoryChartData()
reordered.categories = ['C']
reordered.add_series('second',[33])
reordered.add_series('first',[44])
reordered.add_series('third',[55])
chart.replace_data(reordered)
assert chart.series[1].element.find('c:extLst') is not None
assert chart.has_legend
p.save({path!r})
print('staged')
""", 'Documents')
        self.assertIn('staged', answer, answer)
        with zipfile.ZipFile(io.BytesIO(self.read('chart.pptx'))) as z:
            contents = {key:z.read(key) for key in z.namelist()}
        part = 'ppt/charts/chart1.xml'
        book = 'ppt/embeddings/Microsoft_Excel_Worksheet1.xlsx'
        root = ET.fromstring(contents[part])
        self.assertEqual(root.findall('.//{*}ser')[1].find('{*}extLst').tag.split('}')[-1], 'extLst')
        for case in ('formula', 'mixed', 'external', 'edited'):
            changed = dict(contents)
            if case == 'formula':
                changed[part] = changed[part].replace(b'Data!$A$2:$A$2', b'CUSTOM($A$2)')
            if case == 'mixed':
                changed[part] = changed[part].replace(b'</c:barChart>',b'</c:barChart><c:lineChart/>')
            if case == 'external':
                edge = 'ppt/charts/_rels/chart1.xml.rels'
                changed[edge] = changed[edge].replace(b'Target="../embeddings/', b'TargetMode="External" Target="https://example.org/')
            if case == 'edited':
                buf = io.BytesIO()
                with zipfile.ZipFile(io.BytesIO(contents[book])) as src, zipfile.ZipFile(buf,'w') as dst:
                    for key in src.namelist():
                        dst.writestr(key, src.read(key).replace(b'<v>33</v>',b'<v>123</v>'))
                changed[book] = buf.getvalue()
            buf = io.BytesIO()
            with zipfile.ZipFile(buf,'w') as dst:
                for key, value in changed.items():
                    dst.writestr(key, value)
            self.put(case+'.pptx',buf.getvalue())
        answer = await self.run_script(f"""
from pptx import Presentation
from pptx.chart.data import CategoryChartData
data = CategoryChartData()
data.categories = ['A']
data.add_series('new',[7])
for case in ['formula','mixed','external','edited']:
    p = Presentation({self.work!r}+'/'+case+'.pptx')
    chart = p.slides[0].shapes[0].chart
    try:
        chart.replace_data(data)
    except Exception as error:
        print(case,'refused',str(error))
    p.save({self.work!r}+'/'+case+'-out.pptx')
""", 'Documents')
        for case, reason in [('formula','custom formulas'),('mixed','single supported'),
                             ('external','internal data workbook'),('edited','workbook differs')]:
            self.assertIn(case+' refused', answer, answer)
            self.assertIn(reason, answer, answer)
            with zipfile.ZipFile(io.BytesIO(self.read(case+'.pptx'))) as a, \
                 zipfile.ZipFile(io.BytesIO(self.read(case+'-out.pptx'))) as b:
                for name in (part,book):
                    self.assertEqual(a.read(name),b.read(name))

    async def test_sheet_named_tables_live_registry_and_conflicts(self):
        path = self.work + '/tables.xlsx'
        answer = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table, TableStyleInfo
b = Workbook()
s = b.active
s.append(['Label','Price','Qty','Total'])
s.append(['Apple',10,1,10])
s.append(['Pear',2,1,2])
t = Table(displayName='Sales',ref='A1:B2')
t.tableStyleInfo = TableStyleInfo(name='TableStyleLight9',showRowStripes=True)
s.add_table(t)
s.add_table(Table(displayName='Units',ref='C1:D3'))
other = b.create_sheet('Extra')
other.append(['Name','Value'])
other.append(['One',1])
for owner,name,ref in [(other,'saLes','A1:B2'),(s,'Overlap','B1:C3'),(other,'Empty','D1:E3')]:
    try:
        owner.add_table(Table(displayName=name,ref=ref))
    except Exception as error:
        print('refused',name,str(error))
assert len(other.tables) == 0
try:
    s.merge_cells('A2:B2')
except Exception:
    print('merge refused')
t.ref = 'A1:B3'
assert s.tables['Sales'].ref == 'A1:B3'
b.save({path!r})
b = load_workbook({path!r})
s = b.active
assert len(s.tables) == 2
assert list(s.tables) == ['Sales','Units']
s.tables['Sales'].tableStyleInfo.showColumnStripes = True
b.save({path!r})
print('tables ok')
""", 'Documents')
        for part in ('tables ok','merge refused','refused saLes','refused Overlap','refused Empty'):
            self.assertIn(part, answer, answer)
        with zipfile.ZipFile(io.BytesIO(self.read('tables.xlsx'))) as z:
            xml = ET.fromstring(z.read('xl/tables/table1.xml'))
            self.assertEqual(xml.find('{*}autoFilter').get('ref'), 'A1:B3')
            self.assertEqual(xml.find('{*}tableStyleInfo').get('showColumnStripes'), '1')
            self.assertEqual(xml.find('{*}tableStyleInfo').get('name'), 'TableStyleLight9')
            self.assertEqual(len([k for k in z.namelist() if k.startswith('xl/tables/')]), 2)
            sheet = ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
            self.assertEqual(sheet.find('{*}tableParts').get('count'), '2')

    async def test_sheet_validation_and_conditional_formats_roundtrip(self):
        path = self.work + '/rules.xlsx'
        answer = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule
from openpyxl.styles import PatternFill
b = Workbook()
s = b.active
dv = DataValidation(type="list",formula1='"Yes,No"',allow_blank=True)
s.add_data_validation(dv)
dv.add('A2:A8')
dv.add(s['C2'])
numbers = DataValidation(type="whole",operator="between",formula1=0,formula2=12)
numbers.add('B2:B8')
s.add_data_validation(numbers)
fill = PatternFill(fill_type='solid',fgColor='FF3333')
red = CellIsRule(operator='lessThan',formula=['0'],fill=fill,stopIfTrue=True)
s.conditional_formatting.add('B2:B8',red)
scale = ColorScaleRule(start_type='min',start_color='FF0000',mid_type='percentile',mid_value=50,mid_color='FFFFFF',end_type='max',end_color='00FF00')
s.conditional_formatting.add('A2:A8',scale)
try:
    dv.formula1 = "=WEBSERVICE(A1)"
except Exception:
    print('validation refused')
try:
    red.formula = ["[other.xlsx]Sheet!A1"]
except Exception:
    print('rule refused')
b.save({path!r})
b = load_workbook({path!r})
s = b.active
dv = s.data_validations.dataValidation[0]
assert dv.formula1 == '"Yes,No"'
assert dv.sqref == 'A2:A8 C2'
dv.formula1 = None
try:
    b.save({path!r})
except Exception:
    print('missing operand refused')
dv.formula1 = '"Y,N"'
s.data_validations.dataValidation[1].formula2 = 24
red = s.conditional_formatting['B2:B8'][0]
assert red.formula == ['0']
red.formula = ['10']
assert red.priority == 1
scale = s.conditional_formatting['A2:A8'][0]
assert scale.type == 'colorScale'
s.conditional_formatting.add('F2:F9',CellIsRule(operator='equal',formula=['1']))
del s.conditional_formatting['F2:F9']
extra = DataValidation(type='list',formula1='"a,b"')
s.add_data_validation(extra)
extra.add('G1')
s.data_validations.remove(extra)
b.save({path!r})
print("rules ok")
""", 'Documents')
        for part in ('rules ok','validation refused','rule refused','missing operand refused'):
            self.assertIn(part, answer, answer)
        with zipfile.ZipFile(io.BytesIO(self.read('rules.xlsx'))) as z:
            xml = ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
            styles = ET.fromstring(z.read('xl/styles.xml'))
            self.assertEqual(xml.find('{*}dataValidations').get('count'), '2')
            self.assertEqual(xml.find('.//{*}formula1').text, '"Y,N"')
            self.assertEqual(xml.find('.//{*}formula2').text, '24')
            rules = xml.findall('.//{*}cfRule')
            self.assertEqual([r.get('priority') for r in rules], ['1','2'])
            self.assertEqual(rules[0].find('{*}formula').text,'10')
            dxf = styles.find('{*}dxfs')[int(rules[0].get('dxfId'))]
            self.assertTrue(dxf.find('.//{*}fgColor').get('rgb').endswith('FF3333'))
            self.assertEqual(len(rules[1].findall('{*}colorScale/{*}color')),3)
            self.assertEqual(len(xml.findall('.//{*}c')),0)

    async def test_sheet_print_settings_belong_to_moved_sheet(self):
        path = self.work + '/print.xlsx'
        result = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
b = Workbook()
s = b.active
s.title = "Q1, O'Brien"
s['B3'] = "Item"
assert s['B3'].col_idx == 2
assert s.calculate_dimension() == 'B3:B3'
s.print_area = 'A1:F40'
s.print_title_rows = '1:2'
s.print_title_cols = 'A:B'
s.show_gridlines = False
other = b.create_sheet('Neighbor')
other['D10'] = 1
other.print_area = 'D1:D10'
b.move_sheet(s,1)
b.save({path!r})
b = load_workbook({path!r})
s = b.worksheets[1]
assert s.print_title_rows == '$1:$2'
assert s.print_title_cols == '$A:$B'
assert '$A$1:$F$40' in s.print_area
assert not s.show_gridlines
s.print_title_cols = None
s.title = "Last"
b.save({path!r})
print("print ok")
""", 'Documents')
        self.assertIn('print ok', result, result)
        with zipfile.ZipFile(io.BytesIO(self.read('print.xlsx'))) as z:
            wb = ET.fromstring(z.read('xl/workbook.xml'))
            names = {(n.get('localSheetId'),n.get('name')): n.text for n in wb.findall('.//{*}definedName')}
            self.assertEqual(names, {('0','_xlnm.Print_Area'):"'Neighbor'!$D$1:$D$10",
                                     ('1','_xlnm.Print_Area'):"'Last'!$A$1:$F$40",
                                     ('1','_xlnm.Print_Titles'):"'Last'!$1:$2"})

    async def test_move_sparse_overlap_stops_before_changing_dependencies(self):
        path = self.work + '/moved.xlsx'
        result = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font
b = Workbook()
s = b.active
s['A1'] = 1
s['B1'] = 2
s['A1'].font = Font(bold=True)
s['D2'] = 42
s.move_range('A1:B1',cols=1)
assert s['A1'].value == None and s['B1'].font.bold
s.move_range('B1:C1',rows=1)
assert s['C2'].value == 2 and s['B2'].value == 1
try:
    s.move_range('B2:C2',cols=1)
except Exception as error:
    print('occupied', str(error))
try:
    s.move_range('B2:C2',rows=10,translate=True)
except Exception as error:
    print('translation',str(error))
a = b.create_sheet('Other')
a['B8'] = '=Sheet!B2'
try:
    s.move_range('B2:C2',rows=10)
except Exception as error:
    print('dependency',str(error))
s['E4'] = 'moved'
s.move_range("E4:XFD1000000", rows=1)
b.save({path!r})
b = load_workbook({path!r})
s = b.active
assert s['B2'].value == 1 and s['B2'].font.bold and s['D2'].value == 42
assert s['E5'].value == 'moved' and s['E4'].value == None
assert b['Other']['B8'].value == '=Sheet!B2'
print('move ok')
""", 'Documents')
        for part in ('move ok','occupied','translation','dependency','Other!B8'):
            self.assertIn(part, result, result)

    async def test_sheet_named_styles_notes_and_drawing_lifetime(self):
        path = self.work + '/notes.xlsx'
        answer = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
from openpyxl.styles import NamedStyle, Font, PatternFill
from openpyxl.comments import Comment
b = Workbook()
s = b.active
style = NamedStyle(name="Caption")
style.font = Font(bold=True, color='112233')
style.fill = PatternFill(fill_type='solid',fgColor='3366CC')
style.number_format = '0.00'
b.add_named_style(style)
s['A1'] = 1
s['A1'].style = "Caption"
s['B2'].style = style
s['A1'].comment = Comment('Hello & <text>', 'Editor')
s['C5'].comment = Comment('Second', 'Writer')
b.save({path!r})
b = load_workbook({path!r})
s = b.active
assert 'Caption' in b.named_styles
assert s['A1'].font.bold and s['A1'].style == 'Caption'
assert s['A1'].number_format == '0.00'
assert s['B2'].fill.fgColor.rgb.endswith('3366CC')
assert s['A1'].comment.text == 'Hello & <text>'
assert s['C5'].comment.author == 'Writer'
s['A1'].comment.text = "Updated"
s['C5'].comment = None
s['D1'].style = 'Caption'
cp = b.copy_worksheet(s)
assert cp['A1'].comment.text == 'Updated'
cp['A1'].comment = None
assert cp['A1'].comment == None
assert s['A1'].comment.text == 'Updated'
b.save({path!r})
print("notes ok")
""", 'Documents')
        self.assertIn("notes ok", answer, answer)
        with zipfile.ZipFile(io.BytesIO(self.read('notes.xlsx'))) as z:
            self.assertEqual(len([s for s in z.namelist() if s.endswith('.vml')]),1)
            vml = ET.fromstring(z.read('xl/drawings/vmlDrawing1.vml'))
            self.assertEqual([n.find('{*}Row').text for n in vml.findall('.//{*}ClientData')],['0'])
            comments = ET.fromstring(z.read('xl/comments/comment1.xml'))
            self.assertEqual([n.get('ref') for n in comments.findall('.//{*}comment')],['A1'])
            self.assertEqual(comments.find('.//{*}t').text,'Updated')
            styles = ET.fromstring(z.read('xl/styles.xml'))
            names = {node.get('name'):node.get('xfId') for node in styles.find('{*}cellStyles')}
            self.assertNotEqual(names['Normal'], names['Caption'])
            self.assertIsNone(ET.fromstring(z.read('xl/worksheets/sheet2.xml')).find('{*}legacyDrawing'))
            original = {name: z.read(name) for name in z.namelist()}

        notes = 'xl/comments/comment1.xml'
        drawing = 'xl/drawings/vmlDrawing1.vml'
        rels = 'xl/worksheets/_rels/sheet1.xml.rels'
        rich = original[notes].replace(b'<t xml:space="preserve">Updated</t>', b'<r><t>Updated</t></r>')
        self.assertNotEqual(rich, original[notes])
        mixed = original[drawing].replace(
            b'</xml>', b'<v:shape id="other"><x:ClientData ObjectType="Button"/></v:shape></xml>')
        self.assertNotEqual(mixed, original[drawing])
        for kind, change in (
                ('rich', {notes: rich}), ('mixed', {drawing: mixed}),
                ('shared', {rels.replace('sheet1', 'sheet2'): original[rels]})):
            with self.subTest(kind=kind):
                before = original | change
                stream = io.BytesIO()
                with zipfile.ZipFile(stream, 'w') as package:
                    for key, data in before.items():
                        package.writestr(key, data)
                self.put(kind + '.xlsx', stream.getvalue())
                answer = await self.run_script(f"""
from openpyxl import load_workbook
b = load_workbook({(self.work + '/' + kind + '.xlsx')!r})
s = b.active
try:
    s['A1'].comment = None
except Exception as error:
    print('protected', str(error))
s['F9'] = 12
b.save({(self.work + '/kept.xlsx')!r})
print("saved")
""", 'Documents')
                self.assertIn('protected', answer, answer)
                self.assertIn('saved', answer, answer)
                with zipfile.ZipFile(io.BytesIO(self.read('kept.xlsx'))) as z:
                    for key in (drawing, notes, 'xl/worksheets/sheet2.xml'):
                        self.assertEqual(z.read(key), before[key], key)

    async def test_sheet_edits_keep_neighbor_parts_and_table_ranges(self):
        before = self.work + '/before.xlsx'
        after = self.work + '/after.xlsx'
        answer = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import NamedStyle, Font
from openpyxl.comments import Comment
book = Workbook()
s = book.active
other = book.create_sheet("Other")
other.append(["Code", "Count"])
other.append(["Marker", 17])
other.add_table(Table(displayName="Keep", ref="A1:B2"))
other["A2"].comment = Comment("Keep this", "Author")
other.print_area = "A1:B2"
s.append(["Item", "Qty"])
s.append(["Sample", 5])
book.save({before!r})
book = load_workbook({before!r})
s = book.active
s.add_table(Table(displayName="Items", ref="A1:B2"))
try:
    s.move_range("A2:B2", rows=2)
except Exception as error:
    print("table protected", str(error))
assert s["B2"].value == 5
s["E5"] = "Move"
s.move_range("E5", cols=1)
assert s["F5"].value == "Move"
dv = DataValidation(type="whole", operator="greaterThan", formula1=0)
s.add_data_validation(dv)
dv.add("B2")
s.conditional_formatting.add("B2", CellIsRule(operator="equal", formula=["5"]))
style = NamedStyle(name="ItemTitle")
style.font = Font(bold=True)
book.add_named_style(style)
s["A1"].style = "ItemTitle"
s["A2"].comment = Comment("New note", "Second author")
s.print_area = "A1:F5"
s.show_gridlines = False
book.save({after!r})
check = load_workbook({after!r})
assert check["Other"]["A2"].comment.text == "Keep this"
assert check["Other"].tables["Keep"].ref == "A1:B2"
assert check.active.tables["Items"].ref == "A1:B2"
print("neighbor ok")
""", 'Documents')
        self.assertIn('neighbor ok', answer, answer)
        self.assertIn('table protected', answer, answer)
        with (zipfile.ZipFile(io.BytesIO(self.read('before.xlsx'))) as first,
              zipfile.ZipFile(io.BytesIO(self.read('after.xlsx'))) as last):
            for name in ('xl/worksheets/sheet2.xml', 'xl/worksheets/_rels/sheet2.xml.rels',
                         'xl/tables/table1.xml', 'xl/comments/comment1.xml', 'xl/drawings/vmlDrawing1.vml'):
                self.assertEqual(first.read(name), last.read(name), name)

    async def test_pdf_failed_imports_and_reader_lifetime(self):
        self.put('source.pdf', _positioned_pdf())
        source = self.work + '/source.pdf'
        saved = self.work + '/selection.pdf'
        result = await self.run_script(f"""
from pypdf import PdfReader, PdfWriter
reader = PdfReader({source!r})
page = reader.pages[0]
original = page.extract_text()
assert len(original) > 0
assert reader.decrypt("") == 1
writer = PdfWriter()
writer.add_page(page)
for i in range(3):
    try:
        writer.append({source!r}, pages=[1, 999])
    except Exception:
        print("rejected import")
    writer.append({source!r}, pages=[])
    assert len(writer.pages) == 1
reader.close()
try:
    page.extract_text()
except Exception as error:
    print("cached page blocked", str(error))
assert writer.pages[0].extract_text() == original
writer.append({source!r}, pages=[1])
writer.write({saved!r})
writer.close()
check = PdfReader({saved!r})
assert len(check.pages) == 2 and check.pages[0].extract_text() == original
check.close()
print("independent copies")
""", 'Documents')
        self.assertIn('independent copies', result, result)
        self.assertIn('cached page blocked', result, result)
        self.assertEqual(result.count('rejected import'), 3, result)

    async def test_matplotlib_failed_grid_preserves_session_and_axes(self):
        result = await self.run_script("""
first, ax = plt.subplots(num=7)
ax.plot([0,1],[1,2])
second = plt.figure(num=8)
for number in [7, 9]:
    try:
        plt.subplots(2, 0, num=number)
    except Exception:
        print("rejected grid")
    assert plt.gcf().number == 8
assert len(first.axes) == 1
assert len(second.axes) == 0
assert plt.figure().number == 9
plt.close("all")
print("selection preserved")
""", 'Matplotlib')
        self.assertIn('selection preserved', result, result)
        self.assertEqual(result.count('rejected grid'), 2, result)

    async def test_matplotlib_failed_series_commits_nothing(self):
        result = await self.run_script("""
fig, ax = plt.subplots()
line, = ax.plot(["A","B"],[1,2])
before = fig.to_svg()
for i in range(2):
    try:
        ax.plot([1,2],[3,4],["C","D"],[4,5],[0,1],[2])
    except Exception:
        print("rejected group")
    try:
        ax.scatter(["E","F"],[3,4],s=[1,2,3])
    except Exception:
        print("rejected scatter")
    assert before == fig.to_svg()
line.set_data(["B","G"],[2,5])
assert line.get_xdata(False) == [1,2]
assert before != fig.to_svg()
step, = ax.step(["G","H"],[3,4])
assert step.get_xdata() == ["G","H"]
assert step.get_xdata(False) == [2,3]
plt.close("all")
print("previous series preserved")
""", 'Matplotlib')
        self.assertIn('previous series preserved', result, result)
        self.assertEqual(result.count('rejected group'), 2, result)
        self.assertEqual(result.count('rejected scatter'), 2, result)

    async def test_old_office_handles_cannot_write_into_hidden_or_reused_objects(self):
        path = self.work + '/owned.xlsx'
        result = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
from docx import Document
from pptx import Presentation
w=Workbook()
s=w.active
s["A1"]="old"
s["A1"].hyperlink="https://example.org/a"
old_link=s["A1"].hyperlink
s["A1"].hyperlink="https://example.org/b"
link=s["A1"].hyperlink
s["B1"]="moved"
s["D1"]="neighbor"
cell=s["B1"]
neighbor=s["D1"]
cell.element.set("r","C1")
try:
    cell.value="lost"
except Exception as error:
    print("blocked stale write",error)
assert s["C1"].value=="moved"
assert s["B1"].value==None
neighbor.value="kept"
try:
    old_link.tooltip="lost"
except Exception as error:
    print("blocked stale write",error)
assert s["A1"].hyperlink.tooltip==None
w.save({path!r})
w2=load_workbook({path!r})
assert w2.active["C1"].value=="moved"
assert w2.active["D1"].value=="kept"
assert w2.active["A1"].hyperlink.target=="https://example.org/b"
w.create_sheet("Other")
w.remove(s)
fresh=w.create_sheet("Fresh")
fresh["A1"].hyperlink="https://example.org/current"
props=w.properties
d=Document()
section=d.sections[0]
wp=d.core_properties
t=d.add_table(2,2)
c=t.cell(1,0)
c.text="before"
run=c.paragraphs[0].runs[0]
first=t.cell(0,0).merge(c)
run.text="moved"
assert first.text=="moved"
try:
    c.text="hidden"
except Exception as error:
    print("blocked stale write",error)
assert t.cell(1,0).text=="moved"
deck=Presentation()
slide=deck.slides.add_slide(deck.slide_layouts[6])
shape=slide.shapes.add_table(2,2,10000,10000,3000000,1500000)
row=shape.table.rows[0]
column=shape.table.columns[1]
pp=deck.core_properties
deck.close()
d.close()
try:
    link.target="https://example.org/stale"
except Exception as error:
    print("blocked stale write",error)
assert fresh["A1"].hyperlink.target=="https://example.org/current"
w.close()
for i in range(7):
    try:
        if i==0:
            row.height=11111
        elif i==1:
            column.width=22222
        elif i==2:
            shape.name="gone"
        elif i==3:
            section.left_margin=30000
        elif i==4:
            wp.title="wrong"
        elif i==5:
            props.title="wrong"
        else:
            pp.title="wrong"
    except Exception as error:
        print("blocked stale write",error)
print("validated ownership")
""", 'Documents')
        self.assertIn('validated ownership', result, result)
        self.assertEqual(result.count('blocked stale write'), 11, result)

    async def test_header_merge_preserves_empty_formatting_fields_and_visible_text(self):
        from modules.documents.lib import microviz
        path = self.work + '/bands.docx'
        result = await self.run_script(f"""
from docx import Document
from docx.oxml import OxmlElement
d=Document()
d.add_paragraph("Body")
header=d.sections[0].header
table=header.add_table(1,2,5000000)
cell=table.cell(0,1)
empty=cell.paragraphs[0]
empty.paragraph_format.keep_with_next=True
p=cell.add_paragraph()
p.add_run("Field").italic=True
field=OxmlElement("w:fldSimple")
field.set("w:instr","PAGE")
p.element.append(field)
p.add_hyperlink("HeaderLink","https://example.org/header")
merged=table.cell(0,0).merge(cell)
assert len(merged.paragraphs)==2
empty.paragraph_format.keep_together=True
d.save({path!r})
again=Document({path!r})
assert len(again.sections[0].header.tables[0].cell(0,0).paragraphs)==2
print("saved header")
""", 'Documents')
        self.assertIn('saved header', result, result)
        raw = self.read('bands.docx')
        with zipfile.ZipFile(io.BytesIO(raw)) as pkg:
            part = next(k for k in pkg.namelist() if k.startswith('word/header'))
            header = ET.fromstring(pkg.read(part))
            cell = header.find('.//{*}tc')
            self.assertTrue(cell[-1].tag.endswith('}p'))
            empty, body = cell.findall('./{*}p')
            self.assertIsNone(empty.find('.//{*}t'))
            self.assertIsNotNone(empty.find('.//{*}keepNext'))
            self.assertIsNotNone(empty.find('.//{*}keepLines'))
            self.assertIsNotNone(body.find('.//{*}i'))
            self.assertIn('PAGE', body.find('./{*}fldSimple').attrib.values())
            rid, = body.find('./{*}hyperlink').attrib.values()
            rels = ET.fromstring(pkg.read('word/_rels/' + part.split('/')[-1] + '.rels'))
            self.assertEqual(next(n.get('Target') for n in rels if n.get('Id') == rid), 'https://example.org/header')
        page = microviz.open(raw).pages[0]
        svg = str(page.svg(glyphs='text'))
        for label in ('Field', 'HeaderLink', 'Body'):
            self.assertEqual(svg.count(label), 1)
        self.assertTrue(page.render(dpi=96).png().startswith(b'\x89PNG'))

    async def test_sheet_chart_reference_ownership_and_lifetime(self):
        path = self.work + '/linked.xlsx'
        result = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
from openpyxl.chart import Reference, BarChart
book=Workbook()
source=book.active
source.title="O'Brien"
source.append(["Amount"])
source.append([9])
source.append([18])
labels=book.create_sheet("Labels")
labels.append(["A"])
labels.append(["B"])
output=book.create_sheet("Report")
foreign=Workbook()
gone=book.create_sheet("Old")
bad=BarChart()
bad.add_data(Reference(gone,min_col=1,min_row=1,max_row=2))
book.remove(gone)
other=BarChart()
other.add_data(Reference(foreign.active,min_col=1,min_row=1,max_row=2))
for invalid in [bad, other]:
    try:
        output.add_chart(invalid, "D4")
    except Exception as error:
        print("blocked invalid",error)
foreign.close()
chart=BarChart()
chart.add_data(Reference(source,min_col=1,min_row=1,max_row=3),titles_from_data=True)
chart.set_categories(Reference(labels,min_col=1,min_row=1,max_row=2))
output.add_chart(chart,"B2")
book.save({path!r})
book.close()
book=load_workbook({path!r})
for name in ["O'Brien","Labels"]:
    source=book[name]
    try:
        source.title="Renamed"
    except Exception as error:
        print("blocked rename",error)
    try:
        book.remove(source)
    except Exception as error:
        print("blocked removal",error)
    assert source.title==name
book["Report"].title="Summary"
book.save({path!r})
book.remove(book["Summary"])
book.remove(book["Labels"])
book.active.title="Remaining"
book.save({self.work+'/after.xlsx'!r})
print("remaining",book.active["A3"].value)
""", 'Documents')
        for label in ('invalid','rename','removal'):
            self.assertEqual(result.count("blocked " + label), 2, result)
        self.assertIn("same workbook", result)
        self.assertIn("no longer belongs", result)
        self.assertIn("remaining 18", result)
        with zipfile.ZipFile(path) as archive:
            part, = [n for n in archive.namelist() if n.startswith('xl/charts/chart')]
            xml = ET.fromstring(archive.read(part))
            self.assertEqual([n.text for n in xml.iter() if n.tag.endswith('}f')],
                             ["'O''Brien'!$A$1", "'Labels'!$A$1:$A$2", "'O''Brien'!$A$2:$A$3"])
            self.assertEqual(len([n for n in archive.namelist() if n.startswith('xl/drawings/drawing')]), 1)
        with zipfile.ZipFile(self.work+'/after.xlsx') as archive:
            self.assertFalse(any(n.startswith(('xl/charts/', 'xl/drawings/')) for n in archive.namelist()))

    async def test_sheet_shift_checks_each_dependency_in_a_saved_package(self):
        pixel = b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAACklEQVR4nGNgAAIAAAUAAQyuF2kAAAAASUVORK5CYII=')
        self.put('dot.png', pixel)
        result = await self.run_script(f"""
from openpyxl import Workbook, load_workbook
from openpyxl.chart import Reference, BarChart
from openpyxl.drawing.image import Image
from openpyxl.worksheet.table import Table
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.formatting.rule import CellIsRule
from openpyxl.worksheet.hyperlink import Hyperlink
from docx.oxml import OxmlElement
for kind in ["filter","table","print","name","validation","format","image","chart","location"]:
    book=Workbook()
    s=book.active
    s.title="Data"
    s.append(["Label","Value"])
    s.append(["one",1])
    s.append(["two",2])
    s["A6"]="tail"
    other=book.create_sheet("Other")
    other["A1"]="safe"
    if kind=="filter":
        s.auto_filter.ref="A1:B3"
    elif kind=="table":
        s.add_table(Table(displayName="Metrics",ref="A1:B3"))
    elif kind=="print":
        s.print_area="A1:B3"
    elif kind=="name":
        names=book.element.find("x:definedNames")
        if names==None:
            names=OxmlElement("x:definedNames")
            book.element.append(names)
        item=OxmlElement("x:definedName")
        item.set("name","Metrics")
        item.text="'Data'!$A$1:$B$3"
        names.append(item)
    elif kind=="validation":
        rule=DataValidation(type="whole", operator="between",formula1=0,formula2=10)
        rule.add("B2:B3")
        s.add_data_validation(rule)
    elif kind=="format":
        s.conditional_formatting.add("B2:B3",CellIsRule(operator="greaterThan",formula=["0"]))
    elif kind=="image":
        s.add_image(Image({self.work+'/dot.png'!r}),"B3")
    elif kind=="chart":
        chart=BarChart()
        chart.add_data(Reference(s,min_col=2,min_row=2,max_row=3))
        other.add_chart(chart,"D7")
    elif kind=="location":
        other["A1"].hyperlink=Hyperlink(ref="A1",location="'Data'!B3")
    name={self.work!r}+"/"+kind
    book.save(name+".xlsx")
    book.close()
    book=load_workbook(name+".xlsx")
    s=book.active
    s["F1"]="retained"
    previous=s["B3"]
    try:
        s.insert_rows(3)
    except Exception as error:
        print("dependency blocked",kind,error)
    assert previous.value==2
    assert s["A6"].value=="tail"
    assert s["F1"].value=="retained"
    s.insert_rows(5)
    assert previous.value==2
    assert s["A7"].value=="tail"
    book.save(name+"-shift.xlsx")
    book.close()
    copy=load_workbook(name+"-shift.xlsx")
    assert copy.active["B3"].value==2 and copy.active["A7"].value=="tail"
    assert copy.active["F1"].value=="retained"
    copy.close()
    print("verified dependency",kind)
""", 'Documents')
        self.assertEqual(result.count("dependency blocked"), 9, result)
        self.assertEqual(result.count("verified dependency"), 9, result)
        for kind in ('filter','table','print','name','validation','format','image','chart','location'):
            with self.subTest(kind=kind), zipfile.ZipFile(self.work+'/'+kind+'.xlsx') as old, \
                    zipfile.ZipFile(self.work+'/'+kind+'-shift.xlsx') as new:
                self.assertEqual(set(old.namelist()),set(new.namelist()))
                for key in old.namelist():
                    if key != 'xl/worksheets/sheet1.xml' and key != 'xl/sharedStrings.xml':
                        self.assertEqual(old.read(key),new.read(key),key)
                def structures(pkg):
                    root = ET.fromstring(pkg.read('xl/worksheets/sheet1.xml'))
                    return [ET.tostring(child) for child in root
                            if child.tag.split('}')[-1] not in ('sheetData','dimension')]
                self.assertEqual(structures(old),structures(new))

    async def test_pptx_defaults_preserve_local_format(self):
        path = self.work + '/defaults.pptx'
        result = await self.run_script(f"""
from pptx import Presentation
from pptx.util import Pt
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_THEME_COLOR
from pptx.enum.shapes import MSO_SHAPE
p=Presentation()
s=p.slides.add_slide(p.slide_layouts[0])
frames=[s.shapes.title.text_frame,
        s.shapes.add_textbox(0,0,3000000,600000).text_frame,
        s.shapes.add_shape(MSO_SHAPE.RECTANGLE,0,700000,3000000,700000).text_frame,
        s.shapes.add_table(1,1,0,2000000,3500000,900000).table.cell(0,0).text_frame]
def defaults(font):
    font.bold=True
    font.italic=True
    font.size=Pt(22)
    font.name="Arial"
    font.underline=True
    font.color.theme_color=MSO_THEME_COLOR.ACCENT_2
    font.color.brightness=0.25
for frame in frames:
    for first in [True,False]:
        a=frame.add_paragraph()
        if first:
            defaults(a.font)
        plain=a.add_run()
        plain.text="parent"
        word=a.add_run()
        word.text="local"
        word.hyperlink.address="https://example.org"
        word.font.bold=False
        word.font.italic=False
        word.font.name="Calibri"
        word.font.size=Pt(12)
        word.font.underline=False
        word.font.color.rgb=RGBColor(1,2,3)
        if not first:
            defaults(a.font)
        assert word.font.bold==False and plain.font.bold is None
        assert word.font.name=="Calibri" and word.font.size.pt==12
        assert word.font.italic==False and word.font.underline==False
        assert str(word.font.color.rgb)=="010203" and a.font.color.brightness==0.25
        if first:
            word.font.bold=None
            word.font.italic=None
            word.font.size=None
            word.font.name=None
            word.font.underline=None
            word.font.color.inherit()
            assert word.font.bold is None and word.font.color.rgb is None
        else:
            a.font.bold=None
            a.font.color.inherit()
            assert word.font.bold==False and str(word.font.color.rgb)=="010203"
p.save({path!r})
q=Presentation({path!r})
paras=q.slides[0].shapes.title.text_frame.paragraphs
assert paras[-2].font.color.brightness==0.25
assert paras[-1].runs[1].hyperlink.address=="https://example.org"
print("defaults checked")
""", 'Documents')
        self.assertIn('defaults checked', result, result)
        with zipfile.ZipFile(path) as pkg:
            xml = ET.fromstring(pkg.read('ppt/slides/slide1.xml'))
            linked = [x for x in xml.findall('.//{*}p') if x.find('.//{*}hlinkClick') is not None]
            self.assertEqual(len(linked), 8)
            for i, para in enumerate(linked):
                props = para.find('{*}pPr/{*}defRPr')
                normal, local = [r.find('{*}rPr') for r in para.findall('{*}r')]
                self.assertIsNone(normal.get('b'))
                self.assertIsNone(normal.find('{*}solidFill'))
                if i % 2:
                    self.assertIsNone(props.get('b'))
                    self.assertEqual(local.get('b'), '0')
                else:
                    self.assertIsNone(local.get('b'))
                    self.assertEqual(props.find('.//{*}lumOff').get('val'), '25000')

    async def test_codes_raster_and_vector_contract(self):
        result = await self.run_script(f"""
from pyzbar.pyzbar import decode
from qrcode.image.svg import SvgPathImage
from barcode.writer import ImageWriter
qr=qrcode.make("roundtrip",box_size=5)
im=qr.get_image()
assert im.width==qr.pixel_size and im.height==im.width and im.width!=qr.width
assert im.size==qr.size and len(im.tobytes())==im.width*im.height*3
assert im.getpixel((0,0))==(255,255,255)
for source in [qr,im,im.to_png(),(im.tobytes(),im.width,im.height)]:
    assert decode(source)[0].data=="roundtrip".encode()
vec=qrcode.make("svg",image_factory=SvgPathImage)
assert b"<svg" in vec.to_string()
code=barcode.get("ean13","123456789012",writer=ImageWriter())
out=code.render()
assert out.width>0 and out.height>0
out.save({self.work+'/bars.png'!r})
with open({self.work+'/other.png'!r},"wb") as stream:
    code.write(stream)
for i in range(5):
    try:
        if i==0:
            qrcode.make("abc",fill_colour="oops")
        elif i==1:
            qr.save({self.work+'/bars.png'!r},unknown=True)
        elif i==2:
            decode((b"a",2,3))
        elif i==3:
            code.render({{"format":"weird"}})
        else:
            decode(vec)
    except Exception as e:
        print("rejected",e)
print("codes checked")
""", 'Codes')
        self.assertIn('codes checked', result, result)
        self.assertEqual(result.count('rejected'), 5, result)
        self.assertIn('fill_colour', result)
        self.assertEqual(self.read('bars.png'), self.read('other.png'))

    async def test_matplotlib_results_control_original_axes(self):
        result = await self.run_script("""
fig,ax=plt.subplots()
a,b=ax.plot([0,1],[0,1],[0,1],[1,0])
a.set_color("red")
b.set_label("second")
b.set_linewidth(4)
b.set_data([0,3],[2,4])
assert ax.get_xlim()[1]>=3 and plt.ylim()[1]>=4
assert ax.set_xlim(4,-1)==(4,-1)
assert plt.xlim()==(4,-1)
other=plt.figure()
a.set_label("first")
assert a.get_label()=="first" and b.get_label()=="second"
assert "#ff0000" in fig.to_svg().lower()
print("artists checked")
""", 'Matplotlib')
        self.assertIn('artists checked', result, result)

    async def test_matplotlib_edit_each_result(self):
        cases = (
            ('plot([1,2],[2,1])', 'r[0].set_color("red")'),
            ('step([1,2],[2,1])', 'r[0].set_linewidth(6)'),
            ('scatter([1,1,1],[2,2,2],s=[16,36,49],c=["red","blue","red"])',
             'assert r.get_sizes()==[16,36,49] and len(r.get_offsets())==3\nr.set_sizes([25,81,121])'),
            ('bar([1,2],[2,3])', 'assert r.datavalues==[2,3]\nr[1].set_facecolor("red")\nax.bar_label(r)[1].set_text("edited")'),
            ('barh([1,2],[2,3])', 'r.patches[0].set_color("red")'),
            ('hist([1,2,3,4],bins=2)', 'n,e,b=r\nassert n==[2,2] and len(e)==3\nb[0].set_color("red")'),
            ('pie([1,2],labels=["a","b"],autopct="%1.1f%%")',
             'assert len(r)==3 and r[2][1].get_text()=="66.7%"\nr[2][1].set_text("edited")'),
            ('fill_between([1,2],[1,2])', 'r.set_alpha(0.25)'),
            ('stackplot([1,2],[2,3],[3,4])', 'r[1].set_color("red")'),
            ('errorbar([1,2],[2,3],yerr=0.2,fmt="o",capsize=3)',
             'assert len(r.lines)==3\nr[2][0].set_color("red")'),
            ('boxplot([1,3,5])', 'r["medians"][0].set_color("red")'),
            ('violinplot([1,2,3])', 'r["bodies"][0].set_facecolor("red")'),
            ('imshow([[1,2],[3,4]])', 'assert r.get_array()[0][0]==1\nr.set_data([[4,3],[2,1]])'),
            ('contour([[1,2],[3,4]])', 'assert len(r.levels)>0\nr.set_visible(False)'),
            ('contourf([[1,2],[3,4]])', 'assert len(r.levels)>0\nr.set_visible(False)'),
            ('hexbin([0,1],[0,2])', 'assert sum(r.get_array())==2\nr.set_visible(False)'),
            ('quiver([1],[1],[1],[2])', 'assert r.U==[1]\nr.set_UVC([0],[1])'),
            ('axhline(2)', 'r.set_color("red")'),
            ('axvline(1)', 'r.set_color("red")'),
            ('text(0.5,0.5,"test")', 'r.set_text("edited")\nr.set_position((0.4,0.7))'),
        )
        for owner in ('ax', 'plt'):
            for start in range(0, len(cases), 5):
                with self.subTest(owner=owner, start=start):
                    script = ''.join(f'fig,ax=plt.subplots()\nprint("{call.split("(")[0]}")\n'
                                     f'r={owner}.{call}\nbefore=fig.to_svg()\n{edit}\n'
                                     'assert before!=fig.to_svg()\nplt.close(fig)\n'
                                     for call, edit in cases[start:start+5])
                    result = await self.run_script(script + 'print("edited all")', 'Matplotlib')
                    self.assertIn('edited all', result, result)

    async def test_matplotlib_selection_ticks_and_close(self):
        result = await self.run_script(f"""
fig,axs=plt.subplots(2,2,figsize=(8,6))
assert len(axs.ravel())==4 and len(list(axs.flat))==4
ax=axs[0,0]
assert ax.get_xlim()==(0,1)
a,=ax.plot(["one","two"],[3,5],label="values")
assert a.get_xdata()==["one","two"]
a.set_ydata([7,9])
assert a.get_xdata(False)==[0,1] and a.get_ydata()==[7,9]
title=ax.set_title("before")
title.set_text("after")
ax.set_ylabel("old").set_text("axisY")
legend=ax.legend()
legend.set_visible(False)
ax.set_xticks([0,1],labels=["L","R"],rotation=15)
ax.set_yticks([7,8,9],labels=["seven","eight","nine"])
ax.tick_params(axis="y",labelrotation=15,labelleft=False)
assert ax.get_yticks()==[7,8,9]
note=ax.annotate("note",(1,9),xytext=(-10,10),textcoords="offset points",arrowprops={{"arrowstyle":"->"}})
note.set_text("point")
right=ax.twinx()
right.plot([0,3],[20,80])
assert ax.get_xlim()==right.get_xlim() and ax.get_xlim()[1]>=3
assert ax.set_xlim(4,-1)==right.get_xlim()
right.set_ylim(0,100)
assert ax.get_ylim()!=right.get_ylim()
sns.scatterplot(x=[1,2],y=[3,4],ax=axs[1,1])
second=axs[1,0]
second.set_xscale("log")
second.plot([1,100],[0,2])
assert second.get_xlim()[0]>0
svg=fig.to_svg()
assert "point" in svg and "after" in svg and "axisY" in svg and ">eight<" not in svg
fig.savefig({self.work+'/axes.png'!r})
assert right.get_xlim()==(4,-1)
plt.close(fig)
try:
    a.get_xdata()
except Exception as error:
    print("expired",error)
print("checked axes")
""", 'Matplotlib')
        self.assertIn('checked axes', result, result)
        self.assertIn('expired', result)
        self.assertEqual(self.read('axes.png')[:8], b'\x89PNG\r\n\x1a\n')

    async def test_codes_roundtrip_binary_and_styled(self):
        result = await self.run_script(f"""
from pyzbar.pyzbar import decode
from qrcode.image.styledpil import StyledPilImage
from qrcode.image.styles.moduledrawers import RoundedModuleDrawer
data=b"\\x00\\xff\\x01"
assert decode(qrcode.make(data,box_size=5))[0].data==data
label="Пример 42"
styled=qrcode.make(label,image_factory=StyledPilImage,module_drawer=RoundedModuleDrawer(),box_size=7)
styled.save({self.work+'/styled.png'!r})
assert decode({self.work+'/styled.png'!r})[0].data==label.encode()
print("checked binary and styled")
""", 'Codes')
        self.assertIn('checked binary and styled', result, result)

    async def test_matplotlib_alpha_svg_and_png(self):
        from modules.documents.lib import microimg, microplotlib

        # A known interior point in a 200x200 plot, away from antialiased edges.
        # Allow three byte levels for SVG rounding and raster quantization.
        tolerance = 3
        cases = (
            ('plot', ([0, 2], [1, 1]), dict(linewidth=16)),
            ('scatter', ([1], [1]), dict(s=500)),
            ('bar', ([1], [2]), {}),
            ('fill_between', ([0, 2], [2, 2]), {}),
        )
        styles = (
            (dict(alpha=0.25), '#1f77b4', 0.25),
            (dict(color='red', alpha=0.25), '#ff0000', 0.25),
            (dict(color='red', alpha=0), '#ff0000', 0),
            (dict(color='red', alpha=1), '#ff0000', 1),
            (dict(color=(1., 0., 0., 0.5)), '#ff0000', 0.5),
            (dict(color=(1., 0., 0., 0.5), alpha=0.25), '#ff0000', 0.25),
            (dict(color='none', alpha=1), None, 0),
        )
        for name, args, options in cases:
            for style, color, opacity in styles:
                with self.subTest(method=name, style=style):
                    session = microplotlib.Session()
                    fig, ax = session.subplots(figsize=(2, 2))
                    ax.set_xlim(0, 2)
                    ax.set_ylim(0, 2)
                    getattr(ax, name)(*args, **options, **style)
                    svg = fig.to_svg()
                    session.end()
                    root = ET.fromstring(svg)
                    if color:
                        parents = {child: parent for parent in root.iter() for child in parent}
                        key = 'stroke' if name == 'plot' else 'fill'
                        el = next(e for e in root.iter() if e.get(key) == color)
                        actual = float(el.get(key+'-opacity', '1'))
                        while el is not None:
                            actual *= float(el.get('opacity', '1'))
                            el = parents.get(el)
                        self.assertAlmostEqual(actual, opacity, delta=0.01)
                    frame = microimg.render_svg(svg, fit_max=None).to_frame()
                    png = microimg.encode_png(frame)
                    image = microimg.convert(microimg.decode_png(png).frames[0], 'bgr8')
                    pos = (91*image.width + 111)*3
                    rgb = bytes.fromhex((color or '#ffffff')[1:])
                    for sample, channel in zip(image.data[pos:pos+3], rgb[::-1]):
                        self.assertAlmostEqual(sample, 255+(channel-255)*opacity, delta=tolerance)

    async def test_plot_edge_and_marker_opacity(self):
        from modules.documents.lib import microimg, microplotlib

        session = microplotlib.Session()
        fig, ax = session.subplots(figsize=(2, 2))
        ax.set_xlim(0, 2)
        ax.set_ylim(0, 2)
        ax.bar([1], [2], color='#ff000040', edgecolor='#0000ff80', linewidth=8)
        svg = fig.to_svg()
        bar = next(e for e in ET.fromstring(svg).iter() if e.get('fill') == '#ff0000')
        self.assertEqual((bar.get('fill-opacity'), bar.get('stroke-opacity')), ('0.25', '0.5'))
        frame = microimg.render_svg(svg, fit_max=None).to_frame()
        image = microimg.convert(microimg.decode_png(microimg.encode_png(frame)).frames[0], 'bgr8')
        for x, bgr in [(85, (255, 127, 127)), (111, (191, 191, 255))]:
            pos = (91*image.width+x)*3
            for sample, channel in zip(image.data[pos:pos+3], bgr):
                self.assertAlmostEqual(sample, channel, delta=3)

        fig, ax = session.subplots()
        ax.scatter([1,1,1], [1,1,1], s=500, c=['#ff000080', '#0000ff80', '#ff000040'])
        svg = ET.fromstring(fig.to_svg())
        symbols = {g.get('id'): g.find('{*}path') for g in svg.findall('.//{*}defs/{*}g')}
        marks = [symbols[el.get('href')[1:]] for el in svg.findall('.//{*}use')]
        self.assertEqual([(e.get('fill'), e.get('opacity')) for e in marks],
                         [('#ff0000','0.5'), ('#0000ff','0.5'), ('#ff0000','0.25')])
        session.end()

    async def test_owner_3d_and_errors(self):
        for who in ("ax", "plt"):
            result = await self.run_script("""
fig,ax=plt.subplots()
a,b=WHO.plot([10,20],[2,4],[10,20],[3,6])
a.set_label("A")
b.set_label("B")
b.set_ydata([1,4])
b.set_color("green")
assert a.get_ydata()==[2,4] and b.get_ydata()==[1,4]
step,=WHO.step([1,2],[4,2])
step.set_label("stair")
step.set_data([1,2,3],[2,4,3])
step.set_color("red")
WHO.legend()
assert "stair" in fig.to_svg()
p=WHO.scatter([1,2,3],[3,4,5],s=[1,4,9],c=["red","blue","red"])
sizes=p.get_sizes()
sizes[1]=100
p.set_sizes(sizes)
assert p.get_sizes()==[1,100,9]
bars=WHO.barh([10,20],[3,4])
assert len(bars)==2 and len(list(bars))==2
notes=WHO.bar_label(bars)
notes[1].set_text("chosen")
assert "chosen" in fig.to_svg()
w,t=WHO.pie([1,2])
w[1].set_facecolor("#12ab56")
assert "#12ab56" in fig.to_svg().lower()
im=WHO.imshow([[0,1],[1,0]])
im.set_visible(False)
assert im.get_visible()==False
q=WHO.quiver([0],[0],[1],[2])
sets=WHO.contour([[1,2],[2,3]])
for i in range(10):
    try:
        if i==0:
            bars[3].set_visible(False)
        elif i==1:
            im.set_data([])
        elif i==2:
            q.set_UVC([2,3],[1])
        elif i==3:
            p.set_sizes([1,2])
        elif i==4:
            w[0].set_alpha(5)
        elif i==5:
            notes[0].set_text([])
        elif i==6:
            sets.set_visible("bad")
        elif i==7:
            WHO.errorbar([1],[1],fmt="bad")
        elif i==8:
            WHO.text(0,0,"text").set_position([1])
        else:
            WHO.hexbin([1],[1]).set_visible("bad")
    except Exception as e:
        print("rejected",i,e)
plt.close("all")
fig=plt.figure()
ax=fig.add_subplot(111, projection="3d")
ax.plot3D([0,1],[2,3],[4,5])
ax.scatter3D([1],[2],[3])
ax.bar3d([0],[0],[0],1,1,[3])
ax.plot_wireframe([[1,2],[2,3]])
ax.plot_surface([[1,2],[2,3]])
assert "<svg" in fig.to_svg()
print("checked advanced")
""".replace('WHO',who), 'Matplotlib')
            self.assertIn('checked advanced', result, result)
            self.assertEqual(result.count("rejected"),10,result)
            self.assertIn("bar container",result)
            self.assertNotIn("InternalError",result)

    async def test_plot_level_boundaries_and_bin_counts(self):
        for owner in ('ax', 'plt'):
            result = await self.run_script(f"""
def filled(levels):
    fig,ax=plt.subplots()
    r={owner}.contourf([[0,1],[0,1]],levels=levels)
    assert r.levels==levels
    svg=fig.to_svg()
    plt.close(fig)
    return svg
assert filled([0,0.2,1])!=filled([0,0.8,1])
fig,ax=plt.subplots()
r={owner}.contour([[0,1],[0,1]],levels=[0.1,0.9])
assert r.levels==[0.1,0.9]
bins={owner}.hexbin([0,0,1,1,1],[0,0,1,1,1])
assert bins.get_array()==[2,3]
assert "count: 2" in fig.to_svg() and "count: 3" in fig.to_svg()
for levels in [[1],[2,1],[1,1]]:
    try:
        {owner}.contourf([[1,2],[3,4]],levels=levels)
    except Exception as error:
        print("rejected",error)
print("boundaries checked")
""", 'Matplotlib')
            self.assertIn('boundaries checked', result, result)
            self.assertEqual(result.count("rejected"), 3, result)

    async def test_plot_labels_limits_and_errors(self):
        result = await self.run_script("""
fig,ax=plt.subplots()
a,=ax.plot([10,20],[30,40])
old=plt.xlim()
h=ax.axhline(50)
h.set_label("limit")
assert plt.xlim()==old
a.set_marker("s")
a.set_linestyle("--")
assert a.get_marker()=="s" and a.get_linestyle()=="--"
assert plt.xlim(left=5)==(5,old[1])
a.set_data([1,100],[5,30])
assert ax.get_xlim()==(5,old[1])
assert ax.set_xlim(auto=True)[1]>=100
values,labels=plt.yticks([5,10],["low","middle"])
labels[1].set_text("edited")
labels[1].set_rotation(30)
ax.get_yticklabels()[0].set_visible(False)
assert "edited" in fig.to_svg() and ">low<" not in fig.to_svg()
assert plt.yticks()[1][1].get_text()=="edited"
only=ax.errorbar([5],[8],yerr=1,fmt="none")
assert only.lines[0] is None and len(only.lines[1])==0
mixed=ax.errorbar([5,6],[9,8],yerr=1,xerr=2,capsize=4,fmt="s--")
assert len(mixed[1])==4 and len(mixed[2])==2
mixed.lines[0].set_visible(False)
assert len(ax.pie([1,2]))==2
for i in range(5):
    try:
        if i==0:
            ax.annotate("a",(1,1),xycoords="figure pixels")
        elif i==1:
            a.set_linewidth(-1)
        elif i==2:
            ax.set_yticks([1,2],["x"])
        elif i==3:
            ax.pie([1],autopct="%9999999f")
        else:
            a.set_data([1,2],[1])
    except Exception as error:
        print("rejected",error)
print("checked style and limits")
""", 'Matplotlib')
        self.assertIn('checked style and limits', result, result)
        self.assertEqual(result.count('rejected'), 5, result)
        self.assertNotIn('InternalError', result)


@unittest.skipUnless(heavy_support.HAS_IMAGES, 'модуля изображений нет')
class CodesExchangeTest(_DocumentsFacadeCase):
    extra = ('images',)

    async def test_codes_pillow_transfer(self):
        result = await self.run_script(f"""
from PIL import Image
from pyzbar.pyzbar import decode
qrcode.make("pixels",box_size=5).save({self.work+'/pixels.png'!r})
im=Image.open({self.work+'/pixels.png'!r})
rgb=im.convert("RGB")
w,h=rgb.size
assert decode((rgb.tobytes(),w,h))[0].data==b"pixels"
print("decoded pixels")
decode(im)
""", 'Codes; Pillow')
        self.assertIn('decoded pixels', result, result)
        self.assertIn('Error while running', result, result)
