# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Модуль документов целиком на стенде (навык modules §13): загрузился — все регистрации в реестрах; выгрузился — ни
одной своей регистрации и ни одного предупреждения об автоснятии; состояния в снимке нет; тулы чтения — рестартом,
создания и правки — обрывом.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import importlib

from tests.stand.documents._support import MODULE, DocumentsStandCase

TOOLS = ('read_document', 'extract_tables', 'get_metadata', 'search_document', 'extract_images', 'create_document',
         'create_document_gost', 'convert_document', 'edit_document', 'add_office_chart', 'add_office_shape',
         'render_page', 'render_pages', 'render_pages_overview', 'plot_chart', 'plot_3d', 'plot_stat',
         'render_formula', 'generate_qr', 'generate_barcode', 'read_qr', 'merge_pdf', 'split_pdf')
#: Решения владельца 27.10: этих тулов в первой версии нет.
ABSENT = ('find_documents', 'insert_svg')


class ModuleStand(DocumentsStandCase):
    async def test_registrations(self):
        state = importlib.import_module(f'modules.{MODULE}.state')
        self.assertEqual(set(state.TOOLS), set(TOOLS))
        for name in ABSENT:
            self.assertFalse(self.kernel.tools.kernel_tool_exists_atomic(name), name)
        for name in state.TOOLS:
            self.assertTrue(self.kernel.tools.kernel_tool_exists_atomic(name), name)
        for name in state.EFFECTORS:
            self.assertTrue(self.kernel.multimodal.kernel_effector_exists_atomic(name), name)
        for name in ('get_application_pdf_tokens',
                     'get_application_vnd_openxmlformats_officedocument_wordprocessingml_document_tokens',
                     'converter_application_pdf_extract', 'analyzer_document_is_content', 'analyzer_application_pdf_is_content',
                     'generator_document_office', 'generator_document_pdf', 'generator_document_chart',
                     'generator_document_formula', 'generator_document_code', 'converter_document_render_png',
                     'converter_document_qr_read', 'processor_document_apply', 'processor_document_pdf_merge',
                     'processor_document_pdf_split', 'converter_document_to_pdf'):
            self.assertIn(name, state.EFFECTORS)
        for name in state.ASSERTIONS:
            self.assertTrue(self.kernel.rules.kernel_assertion_exists_atomic(name), name)
        functions = self.kernel.modules.kernel_get_module_public_functions_atomic(MODULE)
        self.assertEqual({f.name for f in functions}, {'render_document_view'})
        self.assert_no_warnings(self.kernel)

    async def test_unload_leaves_nothing(self):
        await self.kernel.kernel_shutdown_async(0)
        self.assertEqual(self.notifications(self.kernel, code='modules.registration_auto_removed'), ())
        self.assertEqual(self.notifications(self.kernel, code='modules.journal_gap'), ())

    async def test_snapshot_contracts(self):
        main = importlib.import_module(f'modules.{MODULE}.main')
        snapshot = importlib.import_module(f'modules.{MODULE}.snapshot')
        self.assertIsNone(main.get_i_state(None, None, ()))
        self.assertIsNone(main.get_p_state(None, None, (), None, ()))
        self.assertTrue(snapshot.ABORT <= set(TOOLS))
        self.assertEqual(snapshot.ABORT, {'create_document', 'create_document_gost', 'convert_document',
                                          'edit_document', 'add_office_chart', 'add_office_shape', 'merge_pdf',
                                          'split_pdf'})
