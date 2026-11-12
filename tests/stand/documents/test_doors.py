# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Две двери модуля документов к своим библиотекам (навык content-modules §10): команды оболочки
(`.safe_shell/codes.py` — `qrencode`, `zbarimg`) и фасады TyphonHeavy (`.facades/` — документы, matplotlib, коды)
находятся в служебных подпапках модуля и работают над копиями либ модуля.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile

from tests._support.module_packages import load_modules
from tests.base import ROOT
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
