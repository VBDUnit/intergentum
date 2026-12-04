# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Стенд вклада модуля документов в интерфейс (`.gui`): настоящие модули `gui` и `documents` и подставной `net` стенда
gui в одном наборе. Скан gui находит просмотрщик, о модуле и анонсы без предупреждений; реестр просмотрщиков
отдаёт типы документов с бекендом; бекенд — публичная функция модуля — отвечает через `api` gui (тело чанка окнами).
Фронт-часть просмотрщика (песочная страница) здесь не исполняется — браузера на стенде нет.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib
import os
import shutil
import tempfile
import unittest
import unittest.mock

from tests.base import ROOT
from tests._support.module_packages import load_modules
from tests.contract.kernel.snapshots._support import SnapshotsAsyncContractCase

GUI = 'gui'
NET = 'net'
DOCUMENTS = 'documents'
NET_DIR = os.path.join(ROOT, 'tests', '_dummies', 'gui_stand', NET)
VIEWER = 'documents.document_viewer'
_SET = []


def gui_and_documents():
    """Папка набора: копии gui (с пустым фронтендом) и documents, подставной net — одна на процесс тестов."""
    if not _SET:
        import atexit
        folder = tempfile.mkdtemp(prefix='fmaos-documents-gui-')
        atexit.register(shutil.rmtree, folder, True)
        ignore = shutil.ignore_patterns('__pycache__', 'tests')
        for name in (GUI, DOCUMENTS):
            shutil.copytree(os.path.join(ROOT, 'modules', name), os.path.join(folder, name), ignore=ignore)
        shutil.copytree(NET_DIR, os.path.join(folder, NET), ignore=ignore)
        frontend = os.path.join(folder, GUI, 'frontend')
        os.makedirs(frontend, exist_ok=True)
        with open(os.path.join(frontend, 'index.html'), 'wb') as stream:
            stream.write(b'<!doctype html><title>documents gui stand</title>')
        _SET.append(folder)
    return _SET[0]


class DocumentsGuiStandCase(SnapshotsAsyncContractCase):
    TABLE = {GUI: {'critical': True}, NET: {'critical': True}, DOCUMENTS: {'critical': True}}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        patcher = unittest.mock.patch('webbrowser.open', return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.kernel = self.make_snapshot_kernel()
        self.addAsyncCleanup(self._shutdown_pool)
        load_modules(self.kernel, gui_and_documents(), self.TABLE)
        self.gui = importlib.import_module('modules.gui.state')
        self.assertTrue(await self.wait_for(lambda: self.gui.CONTRIBUTIONS is not None), 'скан .gui не прошёл')
        self.engine = importlib.import_module(f'modules.{DOCUMENTS}.engine')

    async def _shutdown_pool(self):
        await self.kernel.multimodal.shutdown_pool_async(emergency=True)


DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'


class ViewerTest(DocumentsGuiStandCase):
    def chunk(self, data, hint, extension):
        return self.kernel.activities.kernel_create_binary_chunk_from_bytes_atomic(data, type_hint=hint,
                                                                                   extension=extension)

    async def test_scan_takes_viewer_and_about(self):
        for code in ('gui.viewer_manifest_invalid', 'gui.gui_file_invalid'):
            found = [n for n in self.notifications(self.kernel, code) if n.payload.get('module') == DOCUMENTS]
            self.assertEqual(found, [], code)
        viewers = importlib.import_module('modules.gui.public.viewers')
        registry = viewers.registry_value()
        normalize = importlib.import_module('modules.documents.state').CTX.kernel_normalize_type_hint_atomic
        for content_type in ('application/pdf', DOCX):
            entry = registry.get(normalize(content_type))
            self.assertIsNotNone(entry, content_type)
            self.assertEqual(entry['viewer'], VIEWER)
            self.assertTrue(entry['interactive'] and entry['wants_wheel'] and entry['backend'])
            self.assertEqual(entry['view']['dpi'], 110)
        contributions = self.gui.CONTRIBUTIONS
        self.assertIn(DOCUMENTS, {about.module for about in contributions.about})
        self.assertTrue(any(module == DOCUMENTS for module, _ in contributions.announcements))

    async def test_backend_info_page_thumbs_and_refusals(self):
        api_class = importlib.import_module('modules.gui.server.viewers').ViewerApi
        public = importlib.import_module('modules.documents.public.viewer')
        doc = self.chunk(self.engine.create('# Один\n\nтекст', to='docx'), DOCX, 'docx')
        kind, info = await public.render_document_view(str(doc.id), 'info', {}, api_class(doc))
        self.assertEqual(info['page_count'], 1)
        content_type, svg = await public.render_document_view(str(doc.id), 'page', {'page': 0}, api_class(doc))
        self.assertEqual(content_type, 'image/svg+xml', 'страница по умолчанию — вектором')
        self.assertIn(b'<svg', svg)
        self.assertIn(b'<use', svg, 'буквы — кривыми, глиф один раз в <defs>, вхождения — ссылками')
        self.assertNotIn(b'<text', svg)
        content_type, png = await public.render_document_view(str(doc.id), 'page',
                                                              {'page': 0, 'format': 'png', 'dpi': 40}, api_class(doc))
        self.assertEqual((content_type, png[:4]), ('image/png', b'\x89PNG'))
        kind, strip = await public.render_document_view(str(doc.id), 'thumbs', {'from': 0, 'count': 3}, api_class(doc))
        self.assertEqual(len(strip['pages']), 1)
        self.assertEqual(await public.render_document_view(str(doc.id), 'page', {'page': 7}, api_class(doc)),
                         ('application/vbdunit-intergentum-record', {'error': 'no_page'}))
        last = await public.render_document_view(str(doc.id), 'page', {'page': info['page_count'] - 1}, api_class(doc))
        self.assertEqual(last[0], 'image/svg+xml',
                         'последняя страница из «info» рисуется: число страниц и рисунок — одна раскладка')
        text = self.chunk(b'just text', None, 'bin')
        self.assertEqual(await public.render_document_view(str(text.id), 'info', {}, api_class(text)),
                         ('application/vbdunit-intergentum-record', {'error': 'not_document'}))


class LayoutFontsTest(DocumentsGuiStandCase):
    async def test_page_count_reading_and_drawing_lay_out_with_the_same_fonts(self):
        """Раскладка страниц зависит от шрифтов: документ, называющий Calibri, встроенными шрифтами занимал 3 страницы,
        шрифтами ОС — 2. Анализатор сведений раскладывал встроенными, рисование — по `[render].system_fonts`; просмотрщик
        просил третью страницу, рендер отказывал, и отказ закрывал весь просмотрщик (12.11). Все эффекторы, которые
        раскладывают страницы, объявляют шрифты одним параметром с одним умолчанием."""
        state = importlib.import_module(f'modules.{DOCUMENTS}.state')
        expected = state.SETTINGS.render.system_fonts
        names = ['analyzer_document_info', 'analyzer_document_pages', 'converter_document_render_png',
                 'converter_document_render_svg']
        extract = [effector.name for effector in state.CTX.kernel_find_effectors_atomic('converter_*_extract', 1000)
                   if effector.owner == DOCUMENTS]
        self.assertTrue(extract, 'у модуля есть извлекатели содержимого')
        names += extract
        for name in names:
            with self.subTest(effector=name):
                effector = state.CTX.kernel_get_effector_atomic(name)
                fields = {field.name: field for field in effector.parameters}
                self.assertIn('system_fonts', fields)
                self.assertEqual(fields['system_fonts'].default, expected)


if __name__ == '__main__':
    unittest.main()
