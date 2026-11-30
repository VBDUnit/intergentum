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
