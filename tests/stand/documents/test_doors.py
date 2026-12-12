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
import shutil
import tempfile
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


def module_set(owner):
    """Папка набора с копиями модуля-двери (`safe_shell` или `typhon_heavy`) и модуля документов."""
    if owner not in _SETS:
        import atexit
        folder = tempfile.mkdtemp(prefix=f'fmaos-documents-{owner}-')
        atexit.register(shutil.rmtree, folder, True)
        for name in (owner, DOCUMENTS):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name),
                            ignore=shutil.ignore_patterns('__pycache__', 'tests'))
        _SETS[owner] = folder
    return _SETS[owner]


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


class FacadeDoorTest(HeavyStandCase):
    async def asyncSetUp(self):
        await super(HeavyStandCase, self).asyncSetUp()
        self.kernel = self.make_tools_kernel()
        load_modules(self.kernel, module_set(heavy_support.MODULE),
                     {heavy_support.MODULE: {'critical': True}, DOCUMENTS: {'critical': False}})
        self.room_id, self.root = self.room(self.kernel)
        self.module_state = importlib.import_module(f'modules.{heavy_support.MODULE}.state')
        self.work = os.path.realpath(self.tmp_dir())

    async def run_script(self, script, packages):
        await self.catalog_ready()
        _, answer = await self.call(script=script, packages=packages, paths=f'{self.work} rw')
        return self.text_of(answer)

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
pages = PdfReader({path!r}).pages
images = pages[0].images
assert images.keys() == ["/Used", ["/Form", "/Unused"], "~0~"]
assert len(images) == 3 and len(pages[1].images) == 0
assert images[0].name == "Used.png" and images[-1].name == "~0~.png"
assert images["/Used"].data == images[["/Form", "/Unused"]].data
for image in images:
    assert image.data[1:4] == b"PNG"
print("all page images verified")
""", 'Documents')
        self.assertIn('all page images verified', result)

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
                (f'doctools.append({path!r}, {path!r}, {frag!r}, sheet="New")', 'formulas=true'),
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
