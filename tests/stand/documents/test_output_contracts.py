# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Generated files from the actual TyphonHeavy worker, checked independently of its facades."""
import io
import re
import zipfile
from xml.etree import ElementTree as ET

from tests.stand.documents.test_doors import _DocumentsFacadeCase


_CODES = {
    'ean13': '1234567890128', 'ean8': '55123457', 'upca': '036000291452',
    'isbn13': '9780306406157', 'jan': '4901234567894', 'code128': 'AB',
}


def _reference_bars(kind, number):
    if kind == 'code128':
        # Code B: start, A, B, checksum (104 + 33 + 2*34) % 103, stop.
        widths = '211214' '111323' '131123' '411131' '2331112'
        return ''.join('10'[i % 2] * int(width) for i, width in enumerate(widths))
    left = '0001101 0011001 0010011 0111101 0100011 0110001 0101111 0111011 0110111 0001011'.split()
    right = [bits.translate(str.maketrans('01', '10')) for bits in left]
    tables = {'L': left, 'G': [bits[::-1] for bits in right], 'R': right}
    if kind == 'upca':
        number = '0' + number
    if kind == 'ean8':
        parity = 'LLLLRRRR'
    else:
        parity = {'0': 'LLLLLL', '1': 'LLGLGG', '4': 'LGLLGG', '9': 'LGGLGL'}[number[0]] + 'RRRRRR'
        number = number[1:]
    digits = [tables[p][int(d)] for p, d in zip(parity, number, strict=True)]
    half = len(digits) // 2
    return '101' + ''.join(digits[:half]) + '01010' + ''.join(digits[half:]) + '101'


def _scan(data, ext):
    if ext == 'svg':
        root = ET.fromstring(data)
        spans = [(int(x), int(width)) for node in root.findall('.//{*}path')
                 for x, width in re.findall(r'M(\d+) \d+h(\d+)v', node.get('d'))]
        return ''.join('1' if any(a <= x < a + w for a, w in spans) else '0'
                       for x in range(1, int(root.get('width')), 3))
    from modules.documents.lib import microimg
    frame = microimg.convert(microimg.decode(data).frames[0], 'bgr8')
    return ''.join('1' if frame.data[(12 * frame.width + x) * 3] < 128 else '0'
                   for x in range(1, frame.width, 3))


class OutputContracts(_DocumentsFacadeCase):
    async def test_barcode_writers(self):
        for ext, signature in [('svg', b'<svg'), ('png', b'\x89PNG'), ('jpg', b'\xff\xd8'), ('gif', b'GIF')]:
            with self.subTest(ext=ext):
                result = await self.run_script(f"""
from barcode.writer import ImageWriter, SVGWriter
ext={ext!r}
for kind, full in {list(_CODES.items())!r}:
    name={self.work!r}+"/"+kind
    opts=dict(module_width=0.8, quiet_zone=4, module_height=6, write_text=False)
    writer=SVGWriter()
    if ext!="svg":
        opts["dpi"]=96
        writer=ImageWriter(format=ext)
    payload=full if kind=="code128" else full[:-1]
    code=barcode.get(kind,payload,writer=writer)
    assert code.get_fullcode()==full
    image=code.render(opts)
    if ext!="svg":
        assert image.mode=="RGB" and image.size[0]>100
        raw=image.to_png()
        image.close()
        image.close()
    else:
        raw=image
    with open(name+".render","wb") as stream:
        stream.write(raw)
    assert code.save(name,opts)==name+"."+ext
    with open(name+".stream","wb") as stream:
        assert code.write(stream,opts) is None
print("all writers")
""", 'Codes')
                self.assertIn('all writers', result, result)
                for kind, full in _CODES.items():
                    with self.subTest(kind=kind):
                        data = self.read(kind + '.' + ext)
                        self.assertTrue(data.startswith(signature))
                        self.assertEqual(self.read(kind + '.stream'), data)
                        expected = '00000' + _reference_bars(kind, full) + '00000'
                        self.assertEqual(_scan(data, ext), expected)
                        self.assertEqual(_scan(self.read(kind + '.render'), ext), expected)

    async def test_invalid_writer_options(self):
        result = await self.run_script(f"""
from barcode.writer import ImageWriter
code=barcode.get("ean8","55123450",writer=ImageWriter())
assert code.get_fullcode()=="55123457"
for opts in [dict(module_width=True),dict(module_height=0),dict(dpi=0),dict(quiet_zone=-1),
             dict(write_text="no"),dict(text_distance=-1),dict(font_size=-1),dict(format=""),
             dict(foreground="transparent"),dict(center_text=1),dict(text=2)]:
    try:
        code.save({self.work + '/bad'!r},opts)
    except Exception:
        continue
    raise ValueError("invalid options accepted")
assert code.save({self.work + '/ok'!r},dict(format="GIF",dpi=96))=={self.work + '/ok.gif'!r}
print("validated")
""", 'Codes')
        self.assertIn('validated', result, result)
        self.assertTrue(self.read('ok.gif').startswith(b'GIF'))
        with self.assertRaises(FileNotFoundError):
            self.read('bad.png')

    async def test_close_xml_handles(self):
        result = await self.run_script("""
from docx.oxml import OxmlElement
root=OxmlElement("w:p")
child=OxmlElement("w:r")
root.append(child)
child.close()
assert root.find("w:r") is not None
root.close()
root.close()
print("released")
""", 'Documents')
        self.assertIn('released', result, result)

    async def test_pptx_style_cascade(self):
        from modules.documents import engine
        result = await self.run_script(f"""
from pptx.util import Pt
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_THEME_COLOR
from pptx.enum.shapes import MSO_SHAPE
base={self.work!r}+"/"
def paragraphs(s):
    return [s.shapes.title.text_frame.paragraphs[0],s.shapes[-3].text_frame.paragraphs[0],
            s.shapes[-2].text_frame.paragraphs[0],s.shapes[-1].table.cell(0,0).text_frame.paragraphs[0]]
def parent(f):
    f.name="Times New Roman"
    f.size=Pt(18)
    f.bold=True
    f.italic=True
    f.underline=True
    f.color.theme_color=MSO_THEME_COLOR.ACCENT_2
    f.color.brightness=0.25
def clear(f):
    f.name=None
    f.size=None
    f.bold=None
    f.italic=None
    f.underline=None
    f.color.inherit()
p=pptx.Presentation()
for first in [True,False]:
    slide=p.slides.add_slide(p.slide_layouts[0])
    slide.shapes.add_textbox(Pt(10),Pt(80),Pt(410),Pt(50))
    slide.shapes.add_shape(MSO_SHAPE.RECTANGLE,Pt(10),Pt(150),Pt(410),Pt(50))
    slide.shapes.add_table(1,1,Pt(10),Pt(425),Pt(410),Pt(60))
    for i,para in enumerate(paragraphs(slide)):
        for name in ["Parent","Child","Link"]:
            run=para.add_run()
            run.text=name+str(i)
        run.hyperlink.address="https://example.org/"+str(i)
p.save(base+"control.pptx")
for n in range(2):
    for para in paragraphs(p.slides[n]):
        if n==0:
            parent(para.font)
        f=para.runs[1].font
        f.name="Arial"
        f.size=Pt(12)
        f.bold=False
        f.italic=False
        f.underline=False
        f.color.rgb=RGBColor(1,2,3)
        if n==1:
            parent(para.font)
for stage in range(3):
    path=base+str(stage)+".pptx"
    p.save(path)
    p.close()
    p=pptx.Presentation(path)
    for n in range(2):
        for i,para in enumerate(paragraphs(p.slides[n])):
            f=para.runs[1].font
            assert para.runs[2].hyperlink.address=="https://example.org/"+str(i)
            assert para.runs[0].font.name is None
            if stage<2:
                assert para.font.color.brightness==0.25 and para.font.size.pt==18
            else:
                assert para.font.name is None and para.font.color.theme_color is None
            if stage==0:
                assert f.name=="Arial" and f.size.pt==12 and str(f.color.rgb)=="010203"
                assert f.italic==False and f.bold==False and f.underline==False
                clear(f)
            else:
                assert f.name is None and f.size is None and f.color.rgb is None
                assert f.bold is None and f.italic is None and f.underline is None
                if stage==1:
                    clear(para.font)
print("cascade verified")
""", 'Documents')
        self.assertIn('cascade verified', result, result)
        rasters = []
        for stage in ('control', '0', '1', '2'):
            data = self.read(stage + '.pptx')
            svg, count = engine.render(data, out='svg')
            self.assertEqual(count, 2)
            png, _ = engine.render(data, out='png', dpi=72)
            self.assertEqual(png[0][0], png[1][0])
            rasters.append(png[0][0])
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for i, (page, _, _) in enumerate(svg, 1):
                    root = ET.fromstring(archive.read(f'ppt/slides/slide{i}.xml'))
                    linked = [p for p in root.findall('.//{*}p') if p.find('.//{*}hlinkClick') is not None]
                    self.assertEqual(len(linked), 4)
                    for para in linked:
                        default = para.find('./{*}pPr/{*}defRPr')
                        child = para.findall('./{*}r')[1].find('./{*}rPr')
                        for props, size in [(default, '1800' if stage in ('0', '1') else None),
                                            (child, '1200' if stage == '0' else None)]:
                            self.assertEqual(None if props is None else props.get('sz'), size)
                            if size is None and props is not None:
                                self.assertFalse({'b', 'i', 'u'} & props.attrib.keys())
                                self.assertIsNone(props.find('./{*}solidFill'))
                                self.assertIsNone(props.find('./{*}latin'))
                    if stage in ('control', '2'):
                        continue
                    nodes = list(ET.fromstring(page).iter())
                    actual = {}
                    for index, node in enumerate(nodes):
                        if node.text and re.fullmatch(r'(Parent|Child|Link)[0-3]', node.text):
                            following = nodes[index + 1:index + 2]
                            underline = any(n.tag.endswith('}polyline') and n.get('stroke') == node.get('fill')
                                            for n in following)
                            actual[node.text] = (node.get('font-family').split(',')[0].strip("'"),
                                                 node.get('font-size'), node.get('fill'),
                                                 node.get('font-weight'), node.get('font-style'), underline)
                    for k in range(4):
                        for label in ('Parent', 'Child', 'Link'):
                            local = label == 'Child' and stage == '0'
                            expected = (('Arial', '12', '#010203', None, None, False) if local else
                                        ('Times New Roman', '18', '#F29D64', 'bold', 'italic', True))
                            self.assertEqual(actual[label + str(k)], expected, (stage, i, label, k))
        self.assertEqual(rasters[0], rasters[3])
        self.assertEqual(len(set(rasters)), 3)

    async def test_custom_layout_with_field_and_link(self):
        from modules.documents import engine
        result = await self.run_script(f"""
from pptx.oxml import OxmlElement
from pptx.util import Pt
p=pptx.Presentation()
layout=p.slide_layouts[1]
body=layout.placeholders[0].text_frame.element
styles=body.find("a:lstStyle")
if styles is None:
    styles=OxmlElement("a:lstStyle")
    body.insert(1,styles)
level=OxmlElement("a:lvl1pPr")
props=OxmlElement("a:defRPr")
props.set("i","1")
props.set("sz","2400")
level.append(props)
styles.append(level)
slide=p.slides.add_slide(layout)
frame=slide.shapes.title.text_frame
para=frame.paragraphs[0]
link=para.add_run()
link.text="Source"
link.hyperlink.address="https://example.org/target"
field=OxmlElement("a:fld")
field.set("id","{{B4C31CFD-3D61-4504-BDE5-099FDFBB1EF3}}")
field.set("type","slidenum")
pr=OxmlElement("a:rPr")
pr.set("lang","de-DE")
field.append(pr)
field.append(OxmlElement("a:t"))
para.element.append(field)
base={self.work!r}+"/"
for stage in range(4):
    if stage==1:
        para.font.italic=False
        para.font.size=Pt(16)
    if stage==2:
        para.font.italic=None
        para.font.size=None
    if stage==3:
        frame.fit_text("Arial",max_size=20,italic=True)
    path=base+"layout"+str(stage)+".pptx"
    p.save(path)
    p.close()
    p=pptx.Presentation(path)
    frame=p.slides[0].shapes.title.text_frame
    para=frame.paragraphs[0]
    assert para.runs[0].hyperlink.address=="https://example.org/target"
print("layout verified")
""", 'Documents')
        self.assertIn('layout verified', result, result)
        for stage in range(4):
            data = self.read(f'layout{stage}.pptx')
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                xml = ET.fromstring(archive.read('ppt/slides/slide1.xml'))
                field = xml.find('.//{*}fld')
                self.assertEqual(field.get('id'), '{B4C31CFD-3D61-4504-BDE5-099FDFBB1EF3}')
                self.assertEqual(field.get('type'), 'slidenum')
                props = field.find('./{*}rPr')
                self.assertEqual(props.get('lang'), 'de-DE')
                self.assertEqual(props.get('sz'), '2000' if stage == 3 else None)
                links = ET.fromstring(archive.read('ppt/slides/_rels/slide1.xml.rels'))
                self.assertEqual([x.get('Target') for x in links if x.get('Type').endswith('/hyperlink')],
                                 ['https://example.org/target'])
            svg, _ = engine.render(data, out='svg')
            source = next(n for n in ET.fromstring(svg[0][0]).iter() if n.text == 'Source')
            self.assertEqual(source.get('font-size'), ('24', '16', '24', '20')[stage])
            self.assertEqual(source.get('font-style'), None if stage == 1 else 'italic')

    async def test_independent_bar_and_pie_annotations(self):
        result = await self.run_script("""
fig, axes = plt.subplots(1, 2)
bars = axes[0].bar([1, 2], [2, 3])
notes = axes[0].bar_label(bars, labels=["first-bar", "other-bar"])
wedges, names, percents = axes[1].pie([1, 2], labels=["first-pie", "other-pie"], autopct="%1.1f%%")
percents[0].set_text("first-pct")
for group in [notes, names, percents]:
    assert group[0].get_visible()
    group[0].set_visible(False)
    assert not group[0].get_visible() and group[1].get_visible()
hidden = fig.to_svg()
for group in [notes, names, percents]:
    group[0].set_visible(True)
restored = fig.to_svg()
assert hidden != restored
assert "first-bar" not in hidden and "other-bar" in hidden
assert "first-pct" not in hidden and "first-pct" in restored
assert "first-bar" in restored and "first-pie" in restored
plt.close("all")
print("independent labels")
""", 'Matplotlib')
        self.assertIn('independent labels', result, result)
